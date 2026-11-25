from __future__ import annotations

import json
import random
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import websocket


class SourceError(RuntimeError):
    def __init__(self, message: str, code: str = "SOURCE_ERROR", retry_count: int = 0):
        super().__init__(message)
        self.code = code
        self.retry_count = retry_count


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 4
    base_delay: float = 0.8
    max_delay: float = 20.0
    jitter: float = 0.25

    def delay(self, retry_number: int) -> float:
        raw = min(self.max_delay, self.base_delay * (2 ** max(0, retry_number - 1)))
        return max(0.0, raw + random.uniform(-self.jitter, self.jitter))


def retry_call(operation: Callable[[], Any], policy: RetryPolicy | None = None) -> tuple[Any, int]:
    policy = policy or RetryPolicy()
    retries = 0
    while True:
        try:
            return operation(), retries
        except Exception:
            if retries >= policy.attempts - 1:
                raise
            retries += 1
            time.sleep(policy.delay(retries))


class FixtureClient:
    """Reads source payloads from JSON files, used for backfills and local checks."""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)

    def pages(self, source_key: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        path = self.directory / f"{source_key}.json"
        if not path.exists():
            raise SourceError(f"Fixture not found: {path}", "FIXTURE_NOT_FOUND")
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, list):
            raw_pages = [{"data": value, "page": 1, "last_page": 1}]
        elif isinstance(value, dict) and "pages" in value:
            raw_pages = list(value["pages"])
        else:
            raw_pages = [{"data": value.get("data", value) if isinstance(value, dict) else value, "page": 1, "last_page": 1}]
        return [self._decorate(source_key, page, index + 1) for index, page in enumerate(raw_pages)]

    @staticmethod
    def _decorate(source_key: str, page: Any, fallback_page: int) -> dict[str, Any]:
        if not isinstance(page, dict):
            page = {"data": page}
        result = dict(page)
        result.setdefault("page", fallback_page)
        result.setdefault("last_page", result["page"])
        result.setdefault("request_url", f"fixture://{source_key}")
        result.setdefault("request_params", {})
        result.setdefault("raw_payload", page)
        result.setdefault("source_complete", True)
        return result


class CdpClient:
    """Fetches authenticated Shiftino pages through the existing Chrome CDP tab."""

    def __init__(
        self,
        cdp_url: str = "http://127.0.0.1:55946/json/list",
        origin: str = "https://shiftino.snappshop.ir",
        retry_policy: RetryPolicy | None = None,
    ):
        self.cdp_url = cdp_url
        self.origin = origin.rstrip("/")
        self.retry_policy = retry_policy or RetryPolicy()

    def _tab(self) -> dict[str, Any]:
        with urllib.request.urlopen(self.cdp_url, timeout=5) as response:
            tabs = json.load(response)
        tab = next((item for item in tabs if "shiftino.snappshop.ir" in item.get("url", "") and item.get("webSocketDebuggerUrl")), None)
        if not tab:
            raise SourceError("No logged-in Shiftino tab found on CDP", "NO_LOGGED_IN_TAB")
        return tab

    def _eval_once(self, expression: str) -> Any:
        try:
            tab = self._tab()
            ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=900, suppress_origin=True)
        except Exception as exc:
            raise SourceError(str(exc), "CDP_CONNECT_FAILED") from exc
        try:
            ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expression, "returnByValue": True, "awaitPromise": True}}))
            while True:
                message = json.loads(ws.recv())
                if message.get("id") != 1:
                    continue
                result = message.get("result", {})
                if "exceptionDetails" in result:
                    raise SourceError(str(result["exceptionDetails"]), "CDP_EVALUATION_FAILED")
                value = result.get("result", {}).get("value")
                if value is None:
                    raise SourceError("CDP returned no value", "CDP_EMPTY_RESPONSE")
                return json.loads(value) if isinstance(value, str) else value
        except SourceError:
            raise
        except Exception as exc:
            raise SourceError(str(exc), "CDP_EVALUATION_FAILED") from exc
        finally:
            ws.close()

    def _eval(self, expression: str) -> tuple[Any, int]:
        return retry_call(lambda: self._eval_once(expression), self.retry_policy)

    def pages(self, source_key: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        params = dict(params or {})
        if source_key in {"shifts", "attendance"}:
            expression = self._paged_expression(source_key, params)
        elif source_key == "user_groups":
            expression = self._groups_expression(params)
        elif source_key == "shift_reservations":
            expression = self._reservations_expression(params)
        else:
            raise SourceError(f"Unsupported source: {source_key}", "UNSUPPORTED_SOURCE")
        value, retries = self._eval(expression)
        for page in value:
            page["retry_count"] = retries
        return value

    def _paged_expression(self, source_key: str, params: dict[str, Any]) -> str:
        path = "/admin/shifts" if source_key == "shifts" else "/admin/attendance"
        preferred = "shifts" if source_key == "shifts" else "bookings"
        return f'''(async()=>{{
          const base={json.dumps(self.origin)}, params={json.dumps(params, ensure_ascii=False)}, out=[];
          const sleep=ms=>new Promise(r=>setTimeout(r,ms));
          const fetchText=async u=>{{let last;for(let attempt=0;attempt<6;attempt++){{try{{const r=await fetch(u,{{credentials:'same-origin',headers:{{'X-Requested-With':'XMLHttpRequest'}}}});if(r.status===429||r.status>=500){{last=Error('HTTP '+r.status);await sleep(Math.min(90000,2500*2**attempt+Math.random()*1000));continue}}if(!r.ok)throw Error('HTTP '+r.status+' '+u);return await r.text()}}catch(e){{last=e;if(attempt===3)throw e;await sleep(Math.min(90000,2500*2**attempt+Math.random()*1000))}}}}throw last}};
          const root=(p,key)=>{{const direct=p[key];if(direct&&Array.isArray(direct.data))return direct;for(const k of Object.keys(p)){{const v=p[k];if(v&&Array.isArray(v.data))return v}}return {{data:[],last_page:1}}}};
          let nextUrl=null, previousNext=null; const seenNext=new Set(); const seenRequests=new Set(); for(let page=1,last=1;page<=last || nextUrl;page++){{
            await sleep(1800);const u=new URL({json.dumps(path)},base);
            for(const [k,v] of Object.entries(params)) if(v!==null&&v!==undefined){{if(Array.isArray(v))u.searchParams.set(k,v.join(','));else u.searchParams.set(k,String(v))}}
            if(nextUrl) {{ const next = new URL(nextUrl, base); u.search = next.search; }} else u.searchParams.set('page',String(page)); if(seenRequests.has(u.toString()) || page>500) break; seenRequests.add(u.toString()); const text=await fetchText(u);const doc=new DOMParser().parseFromString(text,'text/html');
            const node=doc.querySelector('#app');if(!node)throw Error('Missing #app in '+u);const props=JSON.parse(node.getAttribute('data-page')).props;const rootData=root(props,{json.dumps(preferred)});last=rootData.last_page||1;
            nextUrl=rootData.next_page_url||null; if(nextUrl && (seenNext.has(nextUrl) || nextUrl===previousNext)) nextUrl=null; if(nextUrl) {{ seenNext.add(nextUrl); previousNext=nextUrl; }}
            out.push({{page,last_page:last,data:rootData.data||[],props,raw_payload:props,request_url:u.toString(),request_params:params,source_complete:page>=last,payload_type:'inertia'}});
          }}return JSON.stringify(out)
        }})()'''

    def _groups_expression(self, params: dict[str, Any]) -> str:
        return f'''(async()=>{{
          const base={json.dumps(self.origin)},out=[];const sleep=ms=>new Promise(r=>setTimeout(r,ms));
          const fetchProps=async path=>{{const u=new URL(path,base);let last;for(let attempt=0;attempt<6;attempt++){{try{{const r=await fetch(u,{{credentials:'same-origin',headers:{{'X-Requested-With':'XMLHttpRequest'}}}});if(r.status===429||r.status>=500){{last=Error('HTTP '+r.status);await sleep(Math.min(90000,2500*2**attempt+Math.random()*1000));continue}}if(!r.ok)throw Error('HTTP '+r.status+' '+u);const d=new DOMParser().parseFromString(await r.text(),'text/html');const node=d.querySelector('#app');if(!node)throw Error('Missing #app '+u);return {{props:JSON.parse(node.getAttribute('data-page')).props,url:u.toString()}}}}catch(e){{last=e;if(attempt===3)throw e;await sleep(Math.min(90000,2500*2**attempt+Math.random()*1000))}}}}throw last}};
          const arr=(v)=>Array.isArray(v)?v:(v&&Array.isArray(v.data)?v.data:[]);const index=await fetchProps('/admin/user-groups');const groups=arr(index.props.groups).filter(g=>g.is_active!==false);out.push({{page:1,last_page:groups.length||1,data:[],props:index.props,raw_payload:index.props,request_url:index.url,request_params:{{}},source_complete:false,payload_type:'inertia'}});
          let page=1;for(const group of groups){{const detail=await fetchProps('/admin/user-groups/'+encodeURIComponent(group.id));const members=arr(detail.props.assignedUsers||detail.props.members||detail.props.users);out.push({{page:++page,last_page:groups.length+2,data:[{{group,members}}],props:detail.props,raw_payload:detail.props,request_url:detail.url,request_params:{{}},source_complete:false,payload_type:'inertia'}});await sleep(2200)}}
          const first=await fetchProps('/admin/users?page=1');const userRoot=first.props.users||{{data:[]}};const users=arr(userRoot);const last=userRoot.last_page||1;out.push({{page:++page,last_page:groups.length+last+1,data:[{{__users_directory:users}}],props:first.props,raw_payload:first.props,request_url:first.url,request_params:{{page:1}},source_complete:last===1,payload_type:'inertia'}});
          for(let p=2;p<=last;p++){{const current=await fetchProps('/admin/users?page='+p);const root=current.props.users||{{data:[]}};out.push({{page:++page,last_page:groups.length+last+1,data:[{{__users_directory:arr(root)}}],props:current.props,raw_payload:current.props,request_url:current.url,request_params:{{page:p}},source_complete:p===last,payload_type:'inertia'}})}}
          return JSON.stringify(out)
        }})()'''

    def _reservations_expression(self, params: dict[str, Any]) -> str:
        shift_ids = params.get("shift_ids") or []
        return f'''(async()=>{{
          const base={json.dumps(self.origin)},ids={json.dumps(shift_ids, ensure_ascii=False)},out=[];const sleep=ms=>new Promise(r=>setTimeout(r,ms));
          const fetchProps=async path=>{{const u=new URL(path,base);let last;for(let attempt=0;attempt<6;attempt++){{try{{const r=await fetch(u,{{credentials:'same-origin',headers:{{'X-Requested-With':'XMLHttpRequest'}}}});if(r.status===429||r.status>=500){{last=Error('HTTP '+r.status);await sleep(Math.min(90000,2500*2**attempt+Math.random()*1000));continue}}if(!r.ok)throw Error('HTTP '+r.status+' '+u);const d=new DOMParser().parseFromString(await r.text(),'text/html');const node=d.querySelector('#app');if(!node)throw Error('Missing #app '+u);return {{props:JSON.parse(node.getAttribute('data-page')).props,url:u.toString()}}}}catch(e){{last=e;if(attempt===3)throw e;await sleep(Math.min(90000,2500*2**attempt+Math.random()*1000))}}}}throw last}};
          const arr=(v)=>Array.isArray(v)?v:(v&&Array.isArray(v.data)?v.data:[]);const find=(p)=>{{for(const k of ['reservations','shiftReservations','assignedUsers','bookedUsers','bookings','users']){{if(p[k]){{const a=arr(p[k]);if(a.length||p[k].data)return a}}}}for(const v of Object.values(p)){{if(v&&typeof v==='object'){{const a=find(v);if(a.length)return a}}}}return []}};
          let page=0;for(const id of ids){{const detail=await fetchProps('/admin/shifts/'+encodeURIComponent(id));const source=find(detail.props);const rows=source.map(x=>{{const user=x.user&&typeof x.user==='object'?x.user:x;return {{...user,shift_id:id,reservation_id:x.id||x.reservation_id||x.reservationId||null,status:x.status||x.reservation_status||'reserved',reserved_at:x.reserved_at||x.created_at||null,canceled_at:x.canceled_at||null}}}});out.push({{page:++page,last_page:ids.length||1,data:rows,props:detail.props,raw_payload:detail.props,request_url:detail.url,request_params:{{shift_id:id}},source_complete:true,payload_type:'inertia'}});await sleep(2200)}}return JSON.stringify(out)
        }})()'''


def flatten_pages(pages: list[dict[str, Any]]) -> list[Any]:
    rows: list[Any] = []
    for page in pages:
        value = page.get("data", page)
        if isinstance(value, list):
            rows.extend(value)
        elif value is not None:
            rows.append(value)
    return rows


