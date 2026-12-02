"""Host pywin32 para um serviço pertencente a uma instância Onmyōji."""
from __future__ import annotations

import argparse
from contextlib import closing
import os
from pathlib import Path
import sys
import threading

# pythonservice.exe pode carregar este arquivo diretamente a partir do registro
# do Windows, fora do contexto do pacote. Mantemos a raiz de ``src`` explícita
# para que os imports absolutos funcionem nos dois modos de carregamento.
source_root = str(Path(__file__).resolve().parents[1])
if source_root not in sys.path: sys.path.insert(0, source_root)

from onmyoji_daemon.instance import identity
from onmyoji_daemon.management import daemon_python
from onmyoji_daemon.supervisor import Supervisor


try:
    import win32service
    import win32serviceutil
except ImportError:
    win32service = win32serviceutil = None


def _service_root(name: str) -> Path:
    """Deriva a raiz da instância a partir do módulo instalado pelo próprio serviço."""
    return Path(__file__).resolve().parents[3]


if win32serviceutil:
    class OnmyojiManagedService(win32serviceutil.ServiceFramework):
        """Host importável pelo pythonservice.exe para uma instância Onmyōji."""
        _svc_name_ = "OnmyojiManagedService"; _svc_display_name_ = "Onmyoji Managed Service"; _svc_description_ = "Onmyōji daemon"

        def __init__(self, values):
            self._svc_name_ = values[0]; self.root = _service_root(values[0]); super().__init__(values); self.stop_event = threading.Event()
        def SvcStop(self): self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING); self.stop_event.set()
        def SvcDoRun(self):
            os.environ["ONMYOJI_DAEMON_PYTHON"] = str(daemon_python(self.root))
            supervisor = Supervisor(self.root); supervisor.stop_event = self.stop_event; supervisor.run_forever()
else:
    class OnmyojiManagedService: pass


def _register_service(root: Path, name: str, executable: Path) -> int:
    """Cria um serviço novo e desfaz somente um cadastro criado nesta chamada."""
    from ntsecuritycon import DELETE

    module = root / "onmyoji-daemon/src/onmyoji_daemon/windows_service.py"
    if not module.is_file() or module.resolve() != module or not executable.is_file():
        print("O host ou o módulo do Serviço do Windows não está disponível na instância.", file=sys.stderr)
        return 2
    try:
        with closing(win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CREATE_SERVICE)) as manager:
            with closing(win32service.CreateService(
                manager, name, name, win32service.SERVICE_CHANGE_CONFIG | DELETE,
                win32service.SERVICE_WIN32_OWN_PROCESS, win32service.SERVICE_AUTO_START,
                win32service.SERVICE_ERROR_NORMAL, f'"{executable}"', None, 0, None, None, None,
            )) as service:
                try:
                    win32service.ChangeServiceConfig2(
                        service, win32service.SERVICE_CONFIG_DESCRIPTION, f"Shikigami {identity(root)} Daemon",
                    )
                    win32serviceutil.InstallPythonClassString(
                        str(module.with_suffix("")) + ".OnmyojiManagedService", name,
                    )
                except (OSError, win32service.error):
                    try:
                        win32service.DeleteService(service)
                    except win32service.error:
                        print("O Windows não removeu o registro incompleto do serviço.", file=sys.stderr)
                    else:
                        print("O Windows não concluiu o cadastro do serviço. A criação foi desfeita.", file=sys.stderr)
                    return 2
    except win32service.error as error:
        if error.winerror in {1073, 1078}:
            print("Já existe um Serviço do Windows com esse nome.", file=sys.stderr)
        else:
            print("O Windows recusou o cadastro do serviço. Confira as permissões do setup.", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False); parser.add_argument("--service-name", required=True); parser.add_argument("--onmyoji-root", type=Path, required=True); args, remainder = parser.parse_known_args(argv)
    if not win32serviceutil: raise RuntimeError("O modo serviço Windows exige pywin32 instalado no Python do daemon.")
    root, name = args.onmyoji_root.resolve(), args.service_name

    OnmyojiManagedService._svc_name_ = name; OnmyojiManagedService._svc_display_name_ = name; OnmyojiManagedService._svc_description_ = f"Shikigami {identity(root)} Daemon"
    executable = daemon_python(root)
    OnmyojiManagedService._exe_name_ = str(executable.parent / "pythonservice.exe")
    if remainder in (["install"], ["--startup", "auto", "install"]):
        return _register_service(root, name, executable.parent / "pythonservice.exe")
    if "install" in remainder:
        print("Argumentos inválidos para o cadastro do Serviço do Windows.", file=sys.stderr)
        return 2
    previous, sys.argv = sys.argv, [sys.argv[0], *remainder]
    try:
        win32serviceutil.HandleCommandLine(OnmyojiManagedService)
    finally: sys.argv = previous
    return 0


if __name__ == "__main__":
    # pywin32 pode manter threads internas depois de HandleCommandLine no modo
    # administrativo de install/remove. Este processo é apenas o registrador;
    # o serviço real é iniciado por pythonservice.exe, que importa este módulo.
    exit_code = main()
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(exit_code)
