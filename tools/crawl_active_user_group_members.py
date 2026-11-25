"""Build a reusable dictionary of members in active Shiftino user groups."""

from __future__ import annotations

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import urllib.request

import websocket


ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs"
CDP_URL = "http://127.0.0.1:55946/json/list"


def cdp_eval(expression: str):
    with urllib.request.urlopen(CDP_URL, timeout=5) as response:
        tabs = json.load(response)
    tab = next((x for x in tabs if x.get("type") == "page" and "shiftino.snappshop.ir" in x.get("url", "")), None)
    if not tab:
        raise RuntimeError("No Shiftino page is open on CDP port 55946")
    ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=180, suppress_origin=True)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": expression, "returnByValue": True, "awaitPromise": True,
        }}))
        while True:
            message = json.loads(ws.recv())
            if message.get("id") != 1:
                continue
            result = message.get("result", {})
            if "exceptionDetails" in result:
                raise RuntimeError(result["exceptionDetails"])
            return json.loads(result["result"]["value"])
    finally:
        ws.close()


JS = r'''(async()=>{
  const sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const props=async url=>{
    for(let attempt=0;attempt<4;attempt++){
      const response=await fetch(url,{credentials:'same-origin',headers:{'X-Requested-With':'XMLHttpRequest'}});
      if(response.status===429){await sleep(2500*(attempt+1));continue;}
      if(!response.ok)throw Error('HTTP '+response.status+' '+url);
      const doc=new DOMParser().parseFromString(await response.text(),'text/html');
      return JSON.parse(doc.querySelector('#app').getAttribute('data-page')).props;
    }
    throw Error('Too many retries '+url);
  };
  const index=await props('/admin/user-groups');
  const groups=index.groups.filter(g=>g.is_active);
  const members=[];
  for(const group of groups){
    const p=await props('/admin/user-groups/'+group.id);
    for(const user of (p.assignedUsers||[])) members.push({...user,group_id:group.id,group_name:group.name,group_is_active:group.is_active});
    await sleep(250);
  }
  const first=await props('/admin/users?page=1');
  const last=first.users.last_page||1;
  const users=[];
  users.push(...(first.users.data||[]));
  for(let page=2;page<=last;page++){
    const p=await props('/admin/users?page='+page);
    users.push(...(p.users.data||[]));
    await sleep(180);
  }
  const byPhone=new Map(users.map(u=>[u.mobile,u]));
  const rows=members.map(m=>{const u=byPhone.get(m.mobile)||{};return {user_id:m.id,name:m.name,mobile:m.mobile,employee_code:m.employee_code||u.employee_code||null,gender:u.gender||null,gender_label:u.gender_label||null,user_is_active:m.is_active??u.is_active??null,group_id:m.group_id,group_name:m.group_name,group_is_active:m.group_is_active,added_at:m.added_at||null};});
  const unique=new Map();
  for(const row of rows){
    const key=row.mobile||row.user_id;
    if(!unique.has(key)) unique.set(key,{user_id:row.user_id,name:row.name,mobile:row.mobile,employee_code:row.employee_code,gender:row.gender,gender_label:row.gender_label,user_is_active:row.user_is_active,groups:[]});
    const user=unique.get(key);
    if(!user.groups.some(g=>g.group_id===row.group_id)) user.groups.push({group_id:row.group_id,group_name:row.group_name,group_is_active:row.group_is_active,added_at:row.added_at});
  }
  return JSON.stringify({read_at:new Date().toISOString(),active_groups:groups,users_total:users.length,members:rows,users:[...unique.values()]});
})()'''


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=pathlib.Path, default=OUT / "active-user-group-members.json")
    parser.add_argument("--xlsx-output", type=pathlib.Path, default=OUT / "active-user-group-members-dictionary.xlsx")
    args = parser.parse_args()
    data = cdp_eval(JS)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    node = shutil.which("node") or str(pathlib.Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe")
    builder = ROOT / "tools" / "build_active_user_group_dictionary.mjs"
    subprocess.run([node, str(builder), str(args.output), str(args.xlsx_output)], check=True)
    print(f"Saved {len(data['members'])} member-group rows from {len(data['active_groups'])} active groups to {args.output}")


if __name__ == "__main__":
    main()
