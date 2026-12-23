import sys


def main() -> int:
    # Before `cli` is imported, which takes four times as long as this hook.
    if sys.argv[1:] == ["chat"]:
        from .chat_hook import main as chat
        return chat()
    from . import cli
    return cli.main()


if __name__ == "__main__":
    raise SystemExit(main())
