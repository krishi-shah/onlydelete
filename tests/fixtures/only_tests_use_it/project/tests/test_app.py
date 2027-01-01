from app import helper, main


def test_both():
    assert main() == 1
    assert helper() == 2
