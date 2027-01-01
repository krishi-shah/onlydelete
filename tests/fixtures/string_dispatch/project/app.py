import sys

import actions


def main():
    getattr(actions, sys.argv[1])()
    return 1


main()
