"""Start V.A.L:  python main.py          (add --debug to open the web inspector)
Use a particular data folder (kept from then on):  python main.py --data-folder "E:\V.A.L\data"
The older Tkinter window is still available:  python main.py --classic"""
import os
import sys
from pathlib import Path

# V.A.L always runs from the folder this file is in, wherever that folder is moved to:
# its own code comes first on the import path (never another copy of V.A.L elsewhere on PYTHONPATH
# or in the venv), and its data folder is <this folder>\data.
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ["VAL_ROOT"] = str(ROOT)

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()     # needed if V.A.L is ever packaged as an .exe
    from val import config
    if "--data-folder" in sys.argv:              # python main.py --data-folder "E:\V.A.L\data"  (or reset)
        i = sys.argv.index("--data-folder")
        target = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
        if not target:
            sys.exit('Usage: python main.py --data-folder "E:\\V.A.L\\data"   (or: --data-folder reset)')
        folder = config.set_data_folder(target)
        print(f"V.A.L: data folder set to {folder}" if folder else "V.A.L: data folder back to the default")
        del sys.argv[i:i + 2]
    config.keep_caches_in_data()          # pip, Deno and Hugging Face caches go to <data>\cache, not C:
    config.report_location()
    if "--classic" in sys.argv:
        from val.ui.main_window import MainWindow
        MainWindow().run()
    else:
        from val.app.window import run
        run(debug="--debug" in sys.argv)
