from pathlib import Path
import sys
import threading, time, webbrowser
from tools.import_shift_export import main as import_shift_export
from shiftino_platform.admin import serve
from shiftino_platform.db import Database
ROOT = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
def main():
    if sys.argv[1:2] == ["--import-shift-export"]:
        del sys.argv[1]
        import_shift_export()
        return
    db=Database(ROOT/'data'/'shiftino.db'); db.init()
    threading.Timer(1.0, lambda:webbrowser.open('http://127.0.0.1:8787')).start()
    try: serve(db,'127.0.0.1',8787)
    finally: db.close()
if __name__=='__main__': main()


