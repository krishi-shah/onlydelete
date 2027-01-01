def public():
    return 1


def _private():
    return 1


class Public:
    def method(self):
        return 1


x = Public()
