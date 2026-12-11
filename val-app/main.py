"""Start V.A.L:  python main.py          (add --debug to open the web inspector)
The older Tkinter window is still available:  python main.py --classic"""
import sys

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()     # needed if V.A.L is ever packaged as an .exe
    if "--classic" in sys.argv:
        from val.ui.main_window import MainWindow
        MainWindow().run()
    else:
        from val.app.window import run
        run(debug="--debug" in sys.argv)
