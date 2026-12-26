import argparse

from dotenv import load_dotenv

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--env", required=True)
    parser.add_argument("--stdio", action="store_true")
    args = parser.parse_args()

    load_dotenv(dotenv_path=f"_env/{args.env}.env", override=True)

    # Imported after load_dotenv: Settings reads the environment on import.
    from src._apps.mcp.__main__ import main

    main(stdio=args.stdio)
