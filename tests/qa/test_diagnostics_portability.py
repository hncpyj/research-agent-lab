from pathlib import Path

from agents import error_diagnostics as diagnostics


def test_native_traceback_selects_deepest_project_file(tmp_path):
    entry = tmp_path / 'train.py'
    wrapper = tmp_path / 'envs' / 'wrappers.py'
    traceback = (
        f'  File "{entry}", line 12, in main\n'
        f'  File "{wrapper}", line 7, in step\n'
        'AttributeError: missing Tuple\n'
    )
    culprit = diagnostics.culprit(traceback, tmp_path)
    assert culprit is not None
    assert Path(culprit.file) == wrapper
    fingerprint = diagnostics.fingerprint(traceback, tmp_path)
    assert fingerprint.culprit_file == 'envs/wrappers.py'
    assert fingerprint.culprit_symbol == 'step'


def test_external_frame_is_not_a_repair_target(tmp_path):
    external = tmp_path.parent / 'dependency.py'
    assert diagnostics.culprit(f'  File "{external}", line 1, in step\n', tmp_path) is None


def test_empty_traceback_has_no_culprit(tmp_path):
    assert diagnostics.culprit('', tmp_path) is None
    assert diagnostics.fingerprint('', tmp_path).exception_type == ''
