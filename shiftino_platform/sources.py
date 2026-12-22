from __future__ import annotations

import base64
import json
import random
import re
import threading
import time
import urllib.request
from urllib.parse import urlsplit
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

import websocket

from .chrome import chrome_executable, launch_chrome, profile_directory
from .user_directory import read_directory


_CHROME_START_LOCK = threading.Lock()
_LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
BROWSER_SESSION_ERRORS = {"CHROME_NOT_FOUND", "CHROME_START_FAILED", "LOGIN_TIMEOUT"}
_RATE_LIMIT = r"""
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const retryAfterMs = response => {
    const header = response.headers.get('Retry-After')?.trim() || '';
    if (/^\d+$/.test(header)) return Number(header) * 1000;
    if (!/[a-z]/i.test(header)) return 0;
    return Math.max(0, Date.parse(header) - Date.now()) || 0;
};
const checkCooldown = () => {
    const remaining = (window.shiftinoPanelRetryAt || 0) - Date.now();
    if (remaining > 0) throw Error('SHIFTINO_RATE_LIMITED Shiftino HTTP 429. Try again in ' +
        Math.ceil(remaining / 1000) + ' seconds.');
};
const recordLimit = (response, attempt, final) => {
    const backoff = Math.min(60000, 3000 * 2 ** Math.min(attempt, 5) + Math.random() * 1000);
    const delay = Math.min(120000, Math.max(retryAfterMs(response), backoff, final ? 30000 : 0));
    window.shiftinoPanelRetryAt = Math.max(window.shiftinoPanelRetryAt || 0, Date.now() + Math.ceil(delay));
};
const fetchRead = async (url, options, timeout, attempts = 3) => {
    for (let attempt = 0; ; attempt++) {
        const remaining = (window.shiftinoPanelRetryAt || 0) - Date.now();
        if (remaining > 0) await sleep(remaining);
        const response = await fetch(url, {...options, signal: AbortSignal.timeout(timeout)});
        if (response.status !== 429) return response;
        recordLimit(response, attempt, attempt + 1 >= attempts);
        await sleep(Math.max(0, window.shiftinoPanelRetryAt - Date.now()));
    }
};
"""
_SESSION_READY = r"""(() => {
    if (document.readyState !== 'complete') return false;
    const navigation = performance.getEntriesByType('navigation')[0];
    const app = document.querySelector('#app');
    if (navigation?.responseStatus === 429 || (!app && /429\s*\|?\s*Too Many Requests/i.test(document.body?.innerText))) {
        throw Error('SHIFTINO_RATE_LIMITED Shiftino HTTP 429. Refresh the Shiftino tab after the limit clears, then retry the update.');
    }
    return Boolean(app);
})()"""
_FETCH_INERTIA = _RATE_LIMIT + """
const fetchProps = async (path, maxAttempts = 5) => {
    const url = new URL(path, base);
    if (location.origin !== base) throw Error('SHIFTINO_LOGIN_REQUIRED');
    for (let attempt = 0; ; attempt++) {
        let retryAfter = 0;
        try {
            const response = await fetchRead(url, {
                credentials: 'same-origin', cache: 'no-store', redirect: 'manual',
                headers: {'X-Requested-With': 'XMLHttpRequest'}
            }, 30000, Math.min(3, maxAttempts));
            if (response.type === 'opaqueredirect' || response.status === 401) {
                throw Error('SHIFTINO_LOGIN_REQUIRED');
            }
            if (response.status >= 500) {
                retryAfter = retryAfterMs(response);
                if (retryAfter > 60000) throw Error('SHIFTINO_REQUEST_REJECTED HTTP ' + response.status + '. Try again later.');
                throw Error('HTTP ' + response.status + ' ' + url.pathname);
            }
            if (!response.ok) throw Error('SHIFTINO_REQUEST_REJECTED HTTP ' + response.status + ' ' + url.pathname);
            const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
            const page = doc.querySelector('#app')?.getAttribute('data-page');
            if (!page) throw Error('Missing Shiftino page data for ' + url.pathname);
            const payload = JSON.parse(page);
            if (!payload.props || typeof payload.props !== 'object') throw Error('Invalid Shiftino page data');
            return {props: payload.props, url: url.toString()};
        } catch (error) {
            if (attempt + 1 >= maxAttempts || /SHIFTINO_LOGIN_REQUIRED|SHIFTINO_REQUEST_REJECTED|SHIFTINO_RATE_LIMITED/.test(error.message)) throw error;
            await sleep(Math.max(retryAfter || 0, 2000 * 2 ** attempt + Math.random() * 500));
        }
    }
};
const readPage = (value, page, label) => {
    const rows = Array.isArray(value) ? value : value?.data;
    const last = Number(value?.last_page ?? 1);
    if (!Array.isArray(rows) || !Number.isInteger(last) || last < page || last > 500
        || (value?.current_page != null && Number(value.current_page) !== page)
        || (value?.next_page_url && page >= last)) {
        throw Error('Incomplete pagination for ' + label);
    }
    return {rows, last};
};
"""


_CSRF_HEADERS = """
const csrfHeaders = () => {
    const token = document.cookie.split('; ').find(item => item.startsWith('XSRF-TOKEN='));
    const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
    const headers = {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'};
    if (token) headers['X-XSRF-TOKEN'] = decodeURIComponent(token.slice('XSRF-TOKEN='.length));
    else if (csrf) headers['X-CSRF-TOKEN'] = csrf;
    else throw Error('SHIFTINO_LOGIN_REQUIRED');
    return headers;
};
"""


class SourceError(RuntimeError):
    def __init__(self, message: str, code: str = "SOURCE_ERROR", retry_count: int = 0, *,
                 retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.retry_count = retry_count
        self.retry_after = retry_after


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
        except Exception as exc:
            if isinstance(exc, SourceError):
                exc.retry_count = max(exc.retry_count, retries)
                if exc.code in BROWSER_SESSION_ERRORS or exc.code in {"REQUEST_REJECTED", "RATE_LIMITED"}:
                    raise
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
    """Fetch authenticated Shiftino pages in a dedicated Chrome profile."""

    def __init__(
        self,
        cdp_url: str | None = None,
        origin: str = "https://shiftino.snappshop.ir",
        retry_policy: RetryPolicy | None = None,
        *,
        profile: Path | None = None,
        on_progress: Callable[[str | None], None] | None = None,
    ):
        self.cdp_url = cdp_url
        self.origin = origin.rstrip("/")
        self.retry_policy = retry_policy or RetryPolicy()
        self.profile = (profile or profile_directory()).resolve()
        self.on_progress = on_progress
        self._target_id: str | None = None
        self._cancel_event = threading.Event()
        self._active_ws = None
        self._ws_lock = threading.Lock()

    def cancel(self) -> None:
        """Interrupt the active browser evaluation, if one is running."""

        self._cancel_event.set()
        with self._ws_lock:
            ws = self._active_ws
        if ws is not None:
            try:
                ws.close(timeout=0)
            except Exception:
                pass

    def _check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise SourceError("Update stopped by user.", "CANCELED")

    @staticmethod
    def _cdp_json(url: str, method: str = "GET", timeout: float = 2) -> Any:
        with _LOCAL_HTTP.open(urllib.request.Request(url, method=method), timeout=timeout) as response:
            return json.load(response)

    def _endpoint(self) -> str:
        if self.cdp_url:
            return self.cdp_url.rsplit("/", 1)[0]
        try:
            port, browser_path, *_ = (self.profile / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()
            endpoint = f"http://127.0.0.1:{int(port)}/json"
            version = self._cdp_json(endpoint + "/version", timeout=0.75)
            if browser_path.startswith("/devtools/browser/") and urlsplit(version["webSocketDebuggerUrl"]).path == browser_path:
                return endpoint
        except (OSError, ValueError, KeyError, TypeError):
            pass
        raise SourceError("Chrome will open automatically when a live update starts.", "CDP_CONNECT_FAILED")

    def _tabs(self, endpoint: str | None = None) -> list[dict[str, Any]]:
        try:
            tabs = self._cdp_json(self.cdp_url or (endpoint or self._endpoint()) + "/list")
            if isinstance(tabs, list):
                return [tab for tab in tabs if isinstance(tab, dict) and tab.get("type") == "page"]
        except (OSError, ValueError) as exc:
            raise SourceError("The Chrome connection was interrupted.", "CDP_CONNECT_FAILED") from exc
        raise SourceError("Chrome returned an invalid tab list.", "CDP_CONNECT_FAILED")

    def _is_admin(self, tab: dict[str, Any]) -> bool:
        url, origin = urlsplit(tab.get("url", "")), urlsplit(self.origin)
        return (
            (url.scheme, url.netloc) == (origin.scheme, origin.netloc)
            and (url.path == "/admin" or url.path.startswith("/admin/"))
            and not {"login", "signin", "sign-in"}.intersection(url.path.lower().split("/"))
            and bool(tab.get("webSocketDebuggerUrl"))
        )

    def admin_tab(self) -> dict[str, Any]:
        tabs = self._tabs()
        if self._target_id:
            target = next((tab for tab in tabs if tab.get("id") == self._target_id), None)
            if target is not None:
                tabs = [target]
            else:
                self._target_id = None
        for tab in tabs:
            if self._is_admin(tab):
                return tab
        raise SourceError("Sign in to Shiftino in the Chrome window.", "NO_LOGGED_IN_TAB")

    def _start_browser(self) -> str:
        executable = chrome_executable()
        if not executable:
            raise SourceError("Install Google Chrome to update live Shiftino data.", "CHROME_NOT_FOUND")
        try:
            launch_chrome(executable, self.profile, self.origin + "/admin/shifts")
        except OSError as exc:
            raise SourceError(f"Could not start Chrome: {exc}", "CHROME_START_FAILED") from exc
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            self._check_cancelled()
            try:
                return self._endpoint()
            except SourceError:
                time.sleep(0.3)
        raise SourceError("Chrome did not connect. Close the Shiftino Chrome window and try again.", "CHROME_START_FAILED")

    def open_admin_tab(self, *, reopen: bool = False, activate: bool = False) -> None:
        with _CHROME_START_LOCK:
            try:
                endpoint = self._endpoint()
            except SourceError:
                self._target_id = None
                self._start_browser()
                return

            tabs = self._tabs(endpoint)
            if not reopen:
                for tab in tabs:
                    url = urlsplit(tab.get("url", ""))
                    if tab.get("id") == self._target_id or self._is_admin(tab) or (
                        f"{url.scheme}://{url.netloc}" == self.origin
                        and {"login", "signin", "sign-in"}.intersection(url.path.lower().split("/"))
                    ):
                        self._target_id = tab.get("id")
                        if activate and self._target_id:
                            try:
                                with _LOCAL_HTTP.open(endpoint + "/activate/" + self._target_id, timeout=2):
                                    pass
                            except OSError as exc:
                                raise SourceError("Could not switch to the Shiftino tab in Chrome.", "CDP_CONNECT_FAILED") from exc
                        return
            try:
                tab = self._cdp_json(endpoint + "/new?" + self.origin + "/admin/shifts", method="PUT")
                self._target_id = tab["id"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise SourceError("Could not open Shiftino in Chrome. Try the update again.", "CDP_CONNECT_FAILED") from exc

    def wait_for_session(self, *, reopen: bool = False, timeout: float = 300) -> dict[str, Any]:
        self._check_cancelled()
        if not reopen:
            try:
                tab = self.admin_tab()
                if self._evaluate(tab, _SESSION_READY, timeout=5):
                    return tab
            except SourceError as exc:
                if exc.code == "RATE_LIMITED":
                    raise
        if self.on_progress:
            self.on_progress("Opening Shiftino in Chrome…")
        try:
            retry_call(lambda: self.open_admin_tab(reopen=reopen), self.retry_policy)
            if self.on_progress:
                self.on_progress("Waiting for Shiftino in Chrome. If prompted, sign in to continue this update.")
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                self._check_cancelled()
                try:
                    tab = self.admin_tab()
                    ready = self._evaluate(tab, _SESSION_READY, timeout=5)
                    if ready:
                        return tab
                except SourceError as exc:
                    if exc.code == "RATE_LIMITED":
                        raise
                    if exc.code == "CDP_CONNECT_FAILED":
                        self.open_admin_tab()
                self._cancel_event.wait(1.5)
            raise SourceError("Timed out waiting for Shiftino. Sign in in Chrome and start the update again.", "LOGIN_TIMEOUT")
        finally:
            if self.on_progress:
                self.on_progress(None)

    def _evaluate(self, tab: dict[str, Any], expression: str, timeout: float) -> Any:
        self._check_cancelled()
        try:
            ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=5, suppress_origin=True,
                                             http_no_proxy=["127.0.0.1", "localhost", "::1"])
        except (OSError, websocket.WebSocketException) as exc:
            raise SourceError(str(exc), "CDP_CONNECT_FAILED") from exc
        with self._ws_lock:
            self._active_ws = ws
        try:
            self._check_cancelled()
            ws.settimeout(timeout)
            ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": expression, "returnByValue": True, "awaitPromise": True}}))
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SourceError("Chrome timed out while reading Shiftino.", "CDP_TIMEOUT")
                ws.settimeout(remaining)
                message = json.loads(ws.recv())
                if message.get("id") != 1:
                    continue
                if "error" in message:
                    raise SourceError(message["error"].get("message", "Chrome rejected the request."), "CDP_EVALUATION_FAILED")
                result = message.get("result", {})
                if "exceptionDetails" in result:
                    details = result["exceptionDetails"]
                    description = details.get("exception", {}).get("description", details.get("text", "Shiftino returned an error."))
                    if "SHIFTINO_LOGIN_REQUIRED" in description:
                        raise SourceError("Sign in again to continue the Shiftino update.", "LOGIN_REQUIRED")
                    if "SHIFTINO_RATE_LIMITED " in description:
                        message = description.split("SHIFTINO_RATE_LIMITED ", 1)[1].splitlines()[0]
                        delay = re.fullmatch(r"Shiftino HTTP 429\. Try again in (\d+) seconds\.", message)
                        raise SourceError(message, "RATE_LIMITED", retry_after=int(delay[1]) if delay else None)
                    if "SHIFTINO_REQUEST_REJECTED" in description:
                        raise SourceError(description.splitlines()[0].split("SHIFTINO_REQUEST_REJECTED ", 1)[-1], "REQUEST_REJECTED")
                    raise SourceError(description.splitlines()[0], "CDP_EVALUATION_FAILED")
                value = result.get("result", {}).get("value")
                if value is None:
                    raise SourceError("CDP returned no value", "CDP_EMPTY_RESPONSE")
                return value
        except SourceError:
            raise
        except (TimeoutError, websocket.WebSocketTimeoutException) as exc:
            raise SourceError("Chrome timed out while reading Shiftino.", "CDP_TIMEOUT") from exc
        except (OSError, websocket.WebSocketException) as exc:
            if self._cancel_event.is_set():
                raise SourceError("Update stopped by user.", "CANCELED") from exc
            raise SourceError("The Chrome connection was interrupted.", "CDP_CONNECT_FAILED") from exc
        except (TypeError, ValueError) as exc:
            raise SourceError("Chrome returned an invalid response.", "CDP_EVALUATION_FAILED") from exc
        finally:
            with self._ws_lock:
                if self._active_ws is ws:
                    self._active_ws = None
            ws.close(timeout=0)

    def _eval(self, expression: str) -> tuple[Any, int]:
        def evaluate() -> list[dict[str, Any]]:
            tab = self.wait_for_session()
            try:
                value = self._evaluate(tab, expression, timeout=900)
            except SourceError as exc:
                if exc.code != "LOGIN_REQUIRED":
                    raise
                tab = self.wait_for_session(reopen=True)
                value = self._evaluate(tab, expression, timeout=900)
            try:
                pages = json.loads(value)
                if isinstance(pages, list) and all(isinstance(page, dict) for page in pages):
                    return pages
            except (TypeError, ValueError):
                pass
            raise SourceError("Shiftino returned an invalid set of pages.", "INCOMPLETE_SOURCE")

        return retry_call(evaluate, self.retry_policy)

    def set_user_active(self, employee_code: str, active: bool) -> None:
        if not employee_code.strip():
            raise ValueError("A personnel code is required to change this account in Shiftino.")
        tab = self.wait_for_session()
        expression = f"""(async () => {{
            const base = {json.dumps(self.origin)}, code = {json.dumps(employee_code)}, active = {json.dumps(active)};
            {_FETCH_INERTIA}
            {_CSRF_HEADERS}
        """ + """
            const normalize = value => String(value ?? '').trim().toUpperCase()
                .replace(/[۰-۹]/g, c => c.charCodeAt(0) - 0x6f0)
                .replace(/[٠-٩]/g, c => c.charCodeAt(0) - 0x660);
            const search = new URLSearchParams({has_contract: '', is_active: '', search: normalize(code)});
            const lookup = async () => {
                const {props} = await fetchProps('/admin/users?' + search, 1);
                const {rows, last} = readPage(props.users, 1, 'user search');
                const matches = rows.filter(user => normalize(user.employee_code) === normalize(code));
                if (last !== 1 || matches.length !== 1)
                    throw Error('Shiftino must return exactly one matching personnel code.');
                const user = matches[0];
                if (!/^[a-zA-Z0-9_-]+$/.test(String(user.id ?? '')) ||
                    ![true, false, 1, 0, '1', '0'].includes(user.is_active))
                    throw Error('Shiftino returned an unknown account ID or status.');
                return {id: user.id, active: Boolean(Number(user.is_active))};
            };
            const before = await lookup();
            if (before.active === active) return true;
            const headers = csrfHeaders();
            // This endpoint toggles. Send once, then verify using a fresh directory read.
            checkCooldown();
            const response = await fetch('/admin/users/' + encodeURIComponent(before.id) + '/toggle-active', {
                method: 'POST', credentials: 'same-origin', headers, body: '{}',
                redirect: 'manual', signal: AbortSignal.timeout(30000)
            });
            if (response.status === 429) recordLimit(response, 0, true);
            if (!response.ok && response.type !== 'opaqueredirect')
                throw Error('Shiftino rejected the account change (HTTP ' + response.status + ').');
            const after = await lookup();
            if (after.id !== before.id || after.active !== active)
                throw Error('Shiftino did not confirm the requested account status.');
            return true;
        })()"""
        if self._evaluate(tab, expression, timeout=100) is not True:
            raise SourceError("Shiftino did not confirm the requested account status.")

    def apply_group_management(self, groups: dict[str, str], target_name: str, mobiles: list[str]) -> dict:
        """Replace one managed group and reconcile active users without a managed group."""
        return self.apply_group_management_batch(groups, [{"group": target_name, "numbers": mobiles}])

    def apply_group_management_batch(self, groups: dict[str, str], assignments: list[dict]) -> dict:
        """Replace every managed group in one pass so users cannot retain duplicates."""
        if not assignments or {item.get("group") for item in assignments} != set(groups):
            raise ValueError("Every managed group must be included in the final update.")
        normalized = []
        for item in assignments:
            name = item.get("group")
            if name not in groups:
                raise ValueError("Unknown target group.")
            normalized.append({"group": name, "id": groups[name], "numbers": item.get("numbers", [])})
        expression = f"""(async()=>{{
            const base={json.dumps(self.origin)}, assignments={json.dumps(normalized, ensure_ascii=False)}, groupIds={json.dumps(groups)};
            {_FETCH_INERTIA}
            {_CSRF_HEADERS}
            const normalize = value => String(value ?? '').replace(/[\\s()-]/g,'').replace(/^\\+98/,'0').replace(/^0098/,'0');
            const headers = csrfHeaders();
            const mutationGap = ms => sleep(ms);
            const postJson = async (path, body) => {{
                await mutationGap(5000);
                const response = await fetchRead(path, {{method:'POST', credentials:'same-origin', headers, body:JSON.stringify(body), redirect:'manual'}}, 60000, 5);
                if (response.status === 429) recordLimit(response, 0, true);
                if (!response.ok && response.type !== 'opaqueredirect') throw Error('Shiftino rejected '+path+' (HTTP '+response.status+').');
            }};
            const remove = async (groupId,id) => {{
                await mutationGap(5000);
                const response = await fetchRead('/admin/user-groups/'+encodeURIComponent(groupId)+'/remove-member/'+encodeURIComponent(id), {{method:'DELETE',credentials:'same-origin',headers,redirect:'manual'}}, 60000, 5);
                if (response.status === 429) recordLimit(response, 0, true);
                if (!response.ok && response.type !== 'opaqueredirect') throw Error('Shiftino rejected member removal (HTTP '+response.status+').');
            }};
            const removeMembers = async (groupId, members) => {{
                const concurrency = 4;
                let next = 0;
                const worker = async () => {{
                    while (next < members.length) {{
                        const index = next++;
                        await remove(groupId, members[index].id);
                    }}
                }};
                await Promise.all(Array.from({{length: Math.min(concurrency, members.length)}}, worker));
            }};
            const checkpointKey=JSON.stringify(assignments.map(item=>[item.id,item.numbers]));
            if (!window.shiftinoGroupManagementCheckpoint || window.shiftinoGroupManagementCheckpoint.key!==checkpointKey) window.shiftinoGroupManagementCheckpoint={{key:checkpointKey,cleared:{{}},users:null,selectedByGroup:null,importMissing:[],added:{{}},fallbackAdded:false}};
            const checkpoint=window.shiftinoGroupManagementCheckpoint;
            const assigned=[];
            for (const item of assignments) {{
                if (checkpoint.cleared[item.id]) continue;
                const detail=await fetchProps('/admin/user-groups/'+encodeURIComponent(item.id),1);
                const members=detail.props.assignedUsers || detail.props.members || detail.props.users || [];
                assigned.push(...members.map(user=>({{...user,group:item.group}})));
                await removeMembers(item.id, members);
                checkpoint.cleared[item.id]=true;
            }}
            const users=checkpoint.users !== null ? checkpoint.users : [];
            if (checkpoint.users === null) {{
                for(let page=1,last=1;page<=last;page++){{
                    const result=await fetchProps('/admin/users?is_active=true&page='+page, 1);
                    const series=readPage(result.props.users,page,'active users'); last=series.last; users.push(...series.rows);
                }}
                checkpoint.users=users;
            }}
            const byMobile = new Map(users.map(user=>[normalize(user.mobile),user]));
            let selectedByGroup=checkpoint.selectedByGroup; let importMissing=checkpoint.importMissing || [];
            if (!selectedByGroup) {{
                selectedByGroup={{}}; const selectedIds=new Set();
                for(const item of assignments) {{ selectedByGroup[item.group]=[]; for(const mobile of item.numbers) {{ const user=byMobile.get(normalize(mobile)); if(user) {{ if(!selectedIds.has(user.id)) {{ selectedByGroup[item.group].push(user.id); selectedIds.add(user.id); }} }} else importMissing.push(mobile); }} }}
                checkpoint.selectedByGroup=selectedByGroup; checkpoint.importMissing=importMissing;
            }}
            for(const item of assignments) {{ if(checkpoint.added[item.id]) continue; for(let i=0;i<selectedByGroup[item.group].length;i+=100) await postJson('/admin/user-groups/'+encodeURIComponent(item.id)+'/add-members',{{user_ids:selectedByGroup[item.group].slice(i,i+100)}}); checkpoint.added[item.id]=true; }}
            const managed = new Set(Object.values(groupIds));
            const memberships = new Map();
            for(const gid of managed) {{
                const result=await fetchProps('/admin/user-groups/'+encodeURIComponent(gid),1);
                for(const user of (result.props.assignedUsers || result.props.members || result.props.users || [])) memberships.set(String(user.id),gid);
            }}
            const fallbackId=groupIds.NewJoiner; const missing=[]; const fallback=[];
            for(const user of users) if(!memberships.has(String(user.id))) {{ missing.push({{id:user.id,name:user.name,mobile:user.mobile,employee_code:user.employee_code}}); fallback.push(user.id); }}
            for(let i=0;i<fallback.length;i+=100) if(fallbackId && !checkpoint.fallbackAdded) await postJson('/admin/user-groups/'+encodeURIComponent(fallbackId)+'/add-members',{{user_ids:fallback.slice(i,i+100)}});
            checkpoint.fallbackAdded=true;
            const unresolved = fallbackId ? [] : missing;
            const selectedTotal=Object.values(selectedByGroup).reduce((total,values)=>total+values.length,0);
            window.shiftinoGroupManagementCheckpoint=null;
            return JSON.stringify({{cleared:assigned.length,assigned:selectedTotal,import_missing:importMissing,fallback_added:fallback.length,missing:unresolved,groups:assignments.map(item=>item.group)}});
        }})()"""
        # Group replacement can remove a large membership set one request at a time.
        # Keep the browser evaluation alive until the operation completes.
        value = self._evaluate(self.wait_for_session(), expression, timeout=3600)
        try:
            result = json.loads(value)
        except (TypeError, ValueError) as exc:
            raise SourceError("Shiftino returned an invalid group update result.", "GROUP_UPDATE_FAILED") from exc
        if not isinstance(result, dict):
            raise SourceError("Shiftino returned an invalid group update result.", "GROUP_UPDATE_FAILED")
        return result

    def activate_shift(self, shift: dict) -> str:
        expected = {key: shift[key] for key in ("id", "task_name", "title", "start_date", "end_date")}
        expression = f"""(async () => {{
            const base = {json.dumps(self.origin)}, expected = {json.dumps(expected)};
            {_FETCH_INERTIA}
            {_CSRF_HEADERS}
        """ + """
            if (location.origin !== base) throw Error('SHIFTINO_LOGIN_REQUIRED');
            const id = String(expected.id);
            if (!/^[a-zA-Z0-9_-]+$/.test(id)) throw Error('Invalid Shiftino shift ID.');
            const path = '/admin/shifts/' + encodeURIComponent(id);
            const state = async () => {
                const {props} = await fetchProps(path, 1);
                const item = props.shift;
                if (!item || String(item.id) !== id ||
                    !['title','task_name','start_date','end_date'].every(key => item[key] === expected[key]))
                    return 'details_changed';
                if (!Object.hasOwn(item, 'canceled_at')) throw Error('Unknown cancellation status.');
                if (item.canceled_at) return 'canceled';
                if ([true, 1, '1'].includes(item.is_active)) return 'active';
                if ([false, 0, '0'].includes(item.is_active)) return 'inactive';
                throw Error('Unknown shift activation status.');
            };
            return await navigator.locks.request('shiftino-panel-activate-' + id, async () => {
                const before = await state();
                if (before === 'active') return 'already_active';
                if (before !== 'inactive') return before;
                const headers = csrfHeaders();
                checkCooldown();
                let response;
                // A failed toggle response can still mean the server applied it.
                // Read back the state even after a timeout, without replaying the POST.
                try {
                    response = await fetch(path + '/toggle-active', {method:'POST', headers, body:'{}',
                        credentials:'same-origin', redirect:'manual', signal:AbortSignal.timeout(30000)});
                } catch (error) {
                    if (!(error instanceof TypeError) && error.name !== 'TimeoutError') throw error;
                }
                if (response?.status === 429) recordLimit(response, 0, true);
                await sleep(1000);
                const after = await state();
                if (after === 'active') return 'activated';
                if (after !== 'inactive') return after;
                return 'not_activated';
            });
        })()"""
        value = self._evaluate(self.wait_for_session(), expression, timeout=110)
        if value not in ("activated", "already_active", "details_changed", "canceled", "not_activated"):
            raise SourceError("Shiftino did not confirm the requested shift status.")
        return value

    def shift_export(self, max_bytes: int) -> bytes:
        return self._download_workbook("/admin/shifts/export", max_bytes)

    def active_user_export(self, max_bytes: int) -> bytes:
        return self._download_workbook("/admin/users/export?is_active=true", max_bytes)

    def user_export(self, max_bytes: int) -> bytes:
        return self._download_workbook("/admin/users/export", max_bytes)

    def _download_workbook(self, path: str, max_bytes: int) -> bytes:
        expression = f"""(async () => {{
            const base = {json.dumps(self.origin)};
            {_RATE_LIMIT}
            if (location.origin !== base) throw Error('SHIFTINO_LOGIN_REQUIRED');
            const response = await fetchRead(base + {json.dumps(path)}, {{
                credentials: 'same-origin', cache: 'no-store', redirect: 'manual'
            }}, 90000);
            if (response.type === 'opaqueredirect' || response.status === 401)
                throw Error('SHIFTINO_LOGIN_REQUIRED');
            if (response.status >= 500)
                throw Error('Shiftino export HTTP ' + response.status);
            if (!response.ok)
                throw Error('SHIFTINO_REQUEST_REJECTED Shiftino export HTTP ' + response.status);
            const workbook = await response.blob();
            if (!workbook.size || workbook.size > {max_bytes})
                throw Error('SHIFTINO_REQUEST_REJECTED Shiftino returned an empty or oversized workbook.');
            return await new Promise((resolve, reject) => {{
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result.split(',')[1]);
                reader.onerror = reject;
                reader.readAsDataURL(workbook);
            }});
        }})()"""

        def download() -> bytes:
            tab = self.wait_for_session()
            try:
                encoded = self._evaluate(tab, expression, timeout=405)
            except SourceError as exc:
                if exc.code != "LOGIN_REQUIRED":
                    raise
                tab = self.wait_for_session(reopen=True)
                encoded = self._evaluate(tab, expression, timeout=405)
            try:
                workbook = base64.b64decode(encoded, validate=True)
            except (TypeError, ValueError) as exc:
                raise SourceError("Shiftino did not return a readable workbook.", "WORKBOOK_DOWNLOAD_FAILED") from exc
            if len(workbook) > max_bytes or not workbook.startswith(b"PK"):
                raise SourceError("Shiftino did not return a valid Excel workbook.", "WORKBOOK_DOWNLOAD_FAILED")
            return workbook

        workbook, _ = retry_call(download, self.retry_policy)
        return workbook

    def pages(self, source_key: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        params = dict(params or {})
        if source_key == "user_directory":
            rows = read_directory(self.user_export(32 * 1024 * 1024))
            return [{"page": 1, "request_url": self.origin + "/admin/users/export",
                     "data": rows, "raw_payload": rows, "source_complete": True}]
        if source_key == "shifts":
            return self._shift_pages(params)
        if source_key == "attendance":
            expression = self._paged_expression(source_key, params)
        elif source_key == "user_groups":
            expression = self._groups_expression(params)
        elif source_key == "shift_reservations":
            return self._reservation_pages(params)
        else:
            raise SourceError(f"Unsupported source: {source_key}", "UNSUPPORTED_SOURCE")
        value, retries = self._eval(expression)
        for page in value:
            page["retry_count"] = retries
        return value

    def _shift_pages(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        def read(filters: dict[str, Any], retry_leaf: bool = True) -> tuple[list[dict[str, Any]], set[str]]:
            pages, retries = self._eval(self._paged_expression("shifts", filters))
            rows = flatten_pages(pages)
            shift_ids = [
                str(next((row[key] for key in ("id", "uuid", "shift_id") if row.get(key) is not None), ""))
                for row in rows if isinstance(row, dict)
            ]
            roots = [(page.get("props") or {}).get("shifts") for page in pages]
            totals = [root["total"] for root in roots if isinstance(root, dict) and root.get("total") is not None]
            unique_ids = set(shift_ids)
            if (pages and pages[-1].get("source_complete") and all(shift_ids)
                    and len(rows) == len(unique_ids)
                    and all(str(total) == str(len(rows)) for total in totals)):
                for page in pages:
                    page["retry_count"] = retries
                return pages, unique_ids

            try:
                start = date.fromisoformat(filters.get("date_from"))
                end = date.fromisoformat(filters.get("date_to"))
            except (TypeError, ValueError):
                start = end = None
            if start is not None and start < end:
                # Shifts sharing a start time can move between pages in the live list.
                middle = start + (end - start) // 2
                left, left_ids = read({**filters, "date_to": middle.isoformat()})
                right, right_ids = read({**filters, "date_from": (middle + timedelta(days=1)).isoformat()})
                if left_ids.isdisjoint(right_ids):
                    return left + right, left_ids | right_ids
                raise SourceError("Shiftino returned the same shifts for separate date ranges. Retry the update.",
                                  "INCOMPLETE_SOURCE")
            if retry_leaf:
                return read(filters, retry_leaf=False)
            raise SourceError("Shiftino returned duplicate or missing shifts across pages. Retry the update.",
                              "INCOMPLETE_SOURCE", retries)

        pages, _ = read(params)
        for number, page in enumerate(pages, 1):
            page.update(page=number, last_page=len(pages), source_complete=number == len(pages))
        return pages

    def shift_page(self, params: dict[str, Any], page: int, next_url: str | None = None) -> dict[str, Any]:
        # A fresh search uses only the batch filters. Pagination links belong to later pages.
        pages, _ = self._eval(self._paged_expression("shifts", params, page=page,
                                                     next_url=next_url if page > 1 else None))
        if len(pages) != 1 or not isinstance(pages[0].get("data"), list):
            raise SourceError("Shiftino returned an incomplete shift page.", "INCOMPLETE_SOURCE")
        return pages[0]

    def _reservation_pages(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        shift_ids = params.get("shift_ids") or []
        pages = []
        batch_size = 20
        try:
            for offset in range(0, len(shift_ids), batch_size):
                self._check_cancelled()
                if self.on_progress:
                    self.on_progress(f"Read reservations for {offset} of {len(shift_ids)} shifts…")
                ids = shift_ids[offset:offset + batch_size]
                batch, retries = self._eval(self._reservations_expression({**params, "shift_ids": ids}))
                if len(batch) != len(ids):
                    raise SourceError("Shiftino returned incomplete reservation pages.", "INCOMPLETE_SOURCE", retries)
                for page in batch:
                    page.update(page=len(pages) + 1, last_page=len(shift_ids), retry_count=retries)
                    pages.append(page)
        finally:
            if self.on_progress and shift_ids:
                self.on_progress(None)
        return pages

    def _paged_expression(self, source_key: str, params: dict[str, Any], *, page: int | None = None,
                          next_url: str | None = None) -> str:
        path = "/admin/shifts" if source_key == "shifts" else "/admin/attendance"
        preferred = "shifts" if source_key == "shifts" else "bookings"
        return f'''(async()=>{{
          const base={json.dumps(self.origin)}, params={json.dumps(params, ensure_ascii=False)}, out=[];
          {_FETCH_INERTIA}
          const first={page or 1}, single={json.dumps(page is not None)};
          let last=first, nextUrl={json.dumps(next_url)};
          for(let page=first;page<=last;page++){{
            if(!single && page>first) await sleep(1800);
            const request=new URL({json.dumps(path)},base);
            if(nextUrl) request.search=new URL(nextUrl,base).search;
            for(const [key,value] of Object.entries(params)) {{
              if(value!=null) request.searchParams.set(key,Array.isArray(value) ? value.join(',') : String(value));
            }}
            request.searchParams.set('page',String(page));
            const {{props,url}}=await fetchProps(request);
            const root=props[{json.dumps(preferred)}];
            let result;
            try {{
              result=readPage(root,page,{json.dumps(preferred)});
            }} catch(error) {{
              if (!single && {json.dumps(source_key == "shifts")}) return '[]';
              throw error;
            }}
            if(single) return JSON.stringify([{{page,last_page:result.last,next_url:root.next_page_url ?? null,data:result.rows}}]);
            if(page>first && result.last!==last) {{
              if ({json.dumps(source_key == "shifts")}) return '[]';
              throw Error('Shiftino page count changed during the update');
            }}
            last=result.last;
            nextUrl=root.next_page_url;
            out.push({{page,last_page:last,data:result.rows,props,raw_payload:props,request_url:url,request_params:params,source_complete:page===last,payload_type:'inertia'}});
          }}return JSON.stringify(out)
        }})()'''

    def _groups_expression(self, params: dict[str, Any]) -> str:
        return f'''(async()=>{{
          const base={json.dumps(self.origin)},out=[];
          {_FETCH_INERTIA}
          const append = ({{props,url}}, data, requestParams) => out.push({{
            page:out.length+1,data,props,raw_payload:props,request_url:url,request_params:requestParams,
            source_complete:false,payload_type:'inertia'
          }});
          const readDirectory = async (path, key, collect) => {{
            for(let page=1,last=1;page<=last;page++){{
              const result=await fetchProps(path+'?page='+page);
              const series=readPage(result.props[key],page,key);
              if(page>1 && series.last!==last) throw Error('Shiftino page count changed for '+key);
              last=series.last;
              append(result, collect(series.rows), {{page}});
            }}
          }};
          const groups=[];
          await readDirectory('/admin/user-groups','groups',rows=>{{
            groups.push(...rows.filter(group=>group.is_active!==false));
            return [];
          }});
          for(const group of groups){{
            const detail=await fetchProps('/admin/user-groups/'+encodeURIComponent(group.id));
            const {{rows:members,last}}=readPage(detail.props.assignedUsers||detail.props.members||detail.props.users,1,'group '+group.id);
            if(last!==1) throw Error('Incomplete membership data for group '+group.id);
            append(detail,[{{group,members}}],{{group_id:group.id}});
            await sleep(2200);
          }}
          await readDirectory('/admin/users','users',rows=>[{{__users_directory:rows}}]);
          for(const page of out) page.last_page=out.length;
          out.at(-1).source_complete=true;
          return JSON.stringify(out)
        }})()'''

    def _reservations_expression(self, params: dict[str, Any]) -> str:
        shift_ids = params.get("shift_ids") or []
        return f'''(async()=>{{
          const base={json.dumps(self.origin)},ids={json.dumps(shift_ids, ensure_ascii=False)},out=[];
          {_FETCH_INERTIA}
          const find=(props)=>{{
            for(const key of ['reservations','shiftReservations','assignedUsers','bookedUsers','bookings','users']){{
              const value=props[key];
              if(Array.isArray(value) || Array.isArray(value?.data)) return value;
            }}
            for(const value of Object.values(props)){{
              if(value && typeof value==='object' && !Array.isArray(value)){{
                const match=find(value);
                if(match!==undefined) return match;
              }}
            }}
          }};
          const readReservations = async id => {{
            const {{props,url}}=await fetchProps('/admin/shifts/'+encodeURIComponent(id));
            const {{rows,last}}=readPage(find(props),1,'reservations for shift '+id);
            if(last!==1) throw Error('Incomplete reservations for shift '+id);
            const reservations=rows.map(row=>{{
              const user=row.user && typeof row.user==='object' ? row.user : (row.user_id ? {{
                id:row.user_id, name:row.user_name||row.name, mobile:row.user_mobile||row.mobile,
                employee_code:row.user_employee_code||row.employee_code
              }} : row);
              return {{...user,user,user_id:row.user_id||user.id||user.user_id,shift_id:id,
                reservation_id:row.reservation_id||row.reservationId||(user!==row?row.id:null),
                status:row.status||row.reservation_status||'reserved',reserved_at:row.reserved_at||row.created_at||null,
                canceled_at:row.canceled_at||null}};
            }});
            return {{data:reservations,props,raw_payload:props,
              request_url:url,request_params:{{shift_id:id}},source_complete:true,payload_type:'inertia'}};
          }};
          for(const id of ids){{
            out.push(await readReservations(id));
            if(out.length<ids.length) await sleep(2200);
          }}return JSON.stringify(out)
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


