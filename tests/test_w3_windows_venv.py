import os
from pathlib import Path
import subprocess
import venv

import pytest

from alture_jarvis import delegate_hook, hook_settings


@pytest.mark.skipif(os.name != "nt", reason="Windows venv redirector")
def test_venv_hooks_identify_the_process_launching_powershell(tmp_path):
    env_dir = tmp_path / "venv"
    venv.EnvBuilder(with_pip=False).create(env_dir)
    code = (
        "import runpy, sys; "
        "print(runpy.run_path(sys.argv[1])['_host_instance']())"
    )
    command = hook_settings.safe_command(
        env_dir / "Scripts" / "python.exe", ["-c", code, Path(delegate_hook.__file__)], 30
    )
    argv = [command["command"], *command["args"]]
    first, second = [subprocess.check_output(argv, timeout=45).decode().strip() for _ in range(2)]
    assert first.partition("-")[0] == str(os.getpid())
    assert second == first
