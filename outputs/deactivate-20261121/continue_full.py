import subprocess,sys
for start in range(int(sys.argv[1]),90,8):
 end=min(start+8,90)
 r=subprocess.run([sys.executable,'-X','utf8','C:/ShiftiNo/outputs/deactivate-20261121/activate_full.py',str(start),str(end)])
 if r.returncode: raise SystemExit(r.returncode)
 print('PROGRESS',end,'/90',flush=True)
