def risky():
    return 1


def main():
    try:
        risky()
    except Exception:
        pass
    return 1


main()
