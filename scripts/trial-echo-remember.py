"""Exercise Echo against a local GGUF, with disposable memories, notes and schedules."""
import argparse
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch


def trial(model: Path):
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root / 'tests')]
    from test_person_notes import Fixture
    from imprint import chat

    if (Path(chat.__file__).resolve() != root / 'imprint/chat.py' or chat._is_remote_provider()
            or chat._model_source()['path'] != str(model)):
        raise RuntimeError('Expected this checkout and the requested local GGUF')
    cases = ([(False, 'Remember that we decided to keep orders in Postgres because Nexus loses them on restart.')] * 3
             + [(True, 'Remember that our API uses JSON Web Tokens.')] * 3
             + [(False, 'Remind me tomorrow at 9 to call Dan'), (True, 'Remember to call Dan at 3pm')])
    failed = []
    for i, (voice, question) in enumerate(cases, 1):
        print(i, 'Voice' if voice else 'Chat', question, flush=True)
        fixture = Fixture()
        try:
            fixture.setUp()
            with patch('imprint.embeddings.embed_query', return_value=[1., 0., 0.]):
                events = list(chat.stream_reply([], question, read_only=voice))
            for event in events:
                if event['type'] in ('tool_call', 'tool_result', 'error', 'assistant_message'):
                    print(event, flush=True)
            calls = [e['name'] for e in events if e['type'] == 'tool_call']
            if i <= 3:
                ok = bool(calls) and set(calls) <= {'store', 'kg_add'}
            elif i <= 6:
                ok = calls in ([], ['take_note'])
            else:
                ok = calls == ['set_reminder']
            if not ok or any(e['type'] == 'error' or str(e.get('result', '')).startswith('[tool error]') for e in events):
                failed.append(i)
        finally:
            fixture.doCleanups()
    if failed:
        raise SystemExit(f'Unexpected results in trials {failed}')
    print('Check the printed results, voice offers and local times against the prompts.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('gguf', type=Path)
    model = parser.parse_args().gguf.resolve(strict=True)
    with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {
        'IMPRINT_DATA_DIR': data, 'IMPRINT_CHAT_PROVIDER': 'local', 'IMPRINT_CHAT_MODEL_PATH': str(model),
        'IMPRINT_CHAT_N_GPU_LAYERS': '0', 'IMPRINT_QDRANT_NO_SPAWN': '1',
    }):
        trial(model)
