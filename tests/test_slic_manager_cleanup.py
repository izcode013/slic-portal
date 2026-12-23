from pathlib import Path

from tools.slic_manager import (
    CleanupResult,
    ProcInfo,
    is_another_manager,
    process_belongs_to_project,
)

PROJECT = Path(r"C:\_EXPORT\Project\SLIC_Portal")


def _proc(pid: int, name: str, cmdline: str, port: int | None = None, ppid: int = 100) -> ProcInfo:
    return ProcInfo(pid=pid, ppid=ppid, name=name, cmdline=cmdline, port=port)


def test_recognises_our_service_command_lines():
    ours = [
        ("web", _proc(2001, "php.exe", "php artisan serve --host=127.0.0.1 --port=8000", port=8000)),
        (
            "web",
            _proc(
                2002,
                "php.exe",
                r"php -S 127.0.0.1:8000 C:\_EXPORT\Project\SLIC_Portal\portal_web\vendor\laravel\framework\src\Illuminate\Foundation\Console\..\resources\server.php",
                port=8000,
            ),
        ),
        ("reverb", _proc(2003, "php.exe", "php artisan reverb:start --host=127.0.0.1 --port=8080", port=8080)),
        ("api", _proc(2004, "python.exe", "python -m uvicorn slicbot_api:app --host 127.0.0.1 --port 8510", port=8510)),
        ("queue", _proc(2005, "php.exe", "php artisan queue:listen --tries=1 --timeout=340")),
        ("queue", _proc(2006, "php.exe", "php artisan queue:work --once --tries=1")),
        ("watch", _proc(2007, "php.exe", "php artisan slic:watch-rigs")),
        ("vite", _proc(2008, "node.exe", r"node C:\_EXPORT\Project\SLIC_Portal\portal_web\node_modules\vite\bin\vite.js", port=5173)),
    ]
    for key, proc in ours:
        assert process_belongs_to_project(proc, service_key=key, root=PROJECT, own_pid=9999, own_ppid=9998)
        assert process_belongs_to_project(proc, service_key=None, root=PROJECT, own_pid=9999, own_ppid=9998)


def test_per_service_key_does_not_match_other_services():
    reverb = _proc(2010, "php.exe", "php artisan reverb:start --port=8080")
    assert not process_belongs_to_project(reverb, service_key="web", root=PROJECT, own_pid=9999, own_ppid=9998)
    assert process_belongs_to_project(reverb, service_key="reverb", root=PROJECT, own_pid=9999, own_ppid=9998)


def test_rejects_foreign_processes_even_on_our_ports():
    foreign = [
        _proc(3001, "nginx.exe", r"C:\nginx\nginx.exe -c conf\nginx.conf", port=8000),
        _proc(3002, "node.exe", r"node C:\other_app\server.js --port 8080", port=8080),
        _proc(3003, "python.exe", r"python C:\other_app\api.py", port=8510),
        _proc(3004, "php.exe", "", port=8000),
    ]
    for proc in foreign:
        assert not process_belongs_to_project(proc, root=PROJECT, own_pid=9999, own_ppid=9998)


def test_never_kills_self_parent_or_another_manager():
    me = _proc(5000, "python.exe", r"python C:\_EXPORT\Project\SLIC_Portal\tools\slic_manager.py", port=8000)
    parent = _proc(4999, "cmd.exe", r"cmd /c python C:\_EXPORT\Project\SLIC_Portal\tools\slic_manager.py", port=8000)
    other_mgr = _proc(5001, "python.exe", r"python C:\_EXPORT\Project\SLIC_Portal\tools\slic_manager.py")

    assert not process_belongs_to_project(me, root=PROJECT, own_pid=5000, own_ppid=4999)
    assert not process_belongs_to_project(parent, root=PROJECT, own_pid=5000, own_ppid=4999)
    assert not process_belongs_to_project(other_mgr, root=PROJECT, own_pid=5000, own_ppid=4999)

    assert not is_another_manager(me, own_pid=5000, own_ppid=4999)
    assert not is_another_manager(parent, own_pid=5000, own_ppid=4999)
    assert is_another_manager(other_mgr, own_pid=5000, own_ppid=4999)


def test_cleanup_summary_names_killed_and_foreign_processes():
    res = CleanupResult(
        killed=[_proc(111, "php.exe", "php artisan serve", port=8000)],
        foreign=[_proc(222, "nginx.exe", "nginx.exe", port=8080)],
    )
    summary = res.format_summary("Stopped.")
    assert "Stopped." in summary
    assert "Also ended 1 leftover process: php (PID 111)." in summary
    assert "Left foreign process alone: nginx (PID 222) on port 8080." in summary
