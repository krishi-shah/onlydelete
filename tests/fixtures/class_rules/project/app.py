import threading


class Base:
    def step(self):
        return 1

    def go(self):
        return self.step()


class Child(Base):
    pass


class Plain:
    def __init__(self):
        self.x = 1

    def dead_method(self):
        return self.x


class Worker(threading.Thread):
    def run_it(self):
        return 1


class Writer:
    def isatty(self):
        return False


class Orphan:
    def method(self):
        return 1


class Root:
    def __init_subclass__(cls):
        print(cls)


class Auto(Root):
    pass


class Registered(threading.local):
    pass


print(Child().go(), Plain(), Worker(), Writer(), Root)
