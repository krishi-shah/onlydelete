def used():
    return 1


def a():
    return b()


def b():
    return C().run()


class C:
    def run(self):
        return 1
