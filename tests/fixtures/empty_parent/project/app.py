import sys

if sys.platform == "win32":
    def only_child():
        return 1
