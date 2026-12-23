import sys


def main() -> int:
    # Before `cli` is imported, which takes four times as long as these hooks.
    if sys.argv[1:] == ["chat"]:
        from .chat_hook import main as chat
        return chat()
    if sys.argv[1:] == ["ask"]:
        from .ask_hook import main as ask
        return ask()
    from . import cli
    return cli.main()


if __name__ == "__main__":
    raise SystemExit(main())
