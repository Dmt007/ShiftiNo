import subprocess
import sys

script='C:/ShiftiNo/outputs/deactivate-20261121/run.py'
begin=int(sys.argv[1]) if len(sys.argv)>1 else 18
for start in range(begin,137,8):
    end=min(start+8,137)
    result=subprocess.run([sys.executable,'-X','utf8',script,'deactivate',str(start),str(end)])
    if result.returncode:
        print('STOPPED: batch needs review',start,end,flush=True)
        sys.exit(result.returncode)
    print('VERIFIED PROGRESS',end,'/ 137',flush=True)
