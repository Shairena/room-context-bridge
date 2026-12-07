"""Save one local vision API key in Windows Credential Manager."""

import argparse
import json

from .local_vision import _endpoint
from .vision_key_dialog import prompt_session_key
from .vision_key_store import require_store, save_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="configured local vision API base URL")
    parser.add_argument("--model", required=True, help="configured vision model ID")
    args = parser.parse_args(argv)
    try:
        _endpoint(args.url, args.model)
        require_store()
        key = prompt_session_key(args.url, args.model, save=True, confirm_http=False)
        if key is None:
            print('{"state":"cancelled"}')
            return 0
        save_key(args.url, args.model, key)
    except Exception:
        print('{"state":"unavailable"}')
        return 2
    print(json.dumps({"state": "saved"}, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
