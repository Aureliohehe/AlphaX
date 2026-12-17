"""Run local workbench tasks serially and retain their execution evidence."""

import math
import os
from pathlib import Path
import json
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque

import backtest_lab
import research


LAUNCHERS = ("demo", "smoke", "preflight")
LOG_TAIL = 300
OUTPUT_LEVEL = re.compile(r"\b(INFO|WARNING|WARN|ERROR|CRITICAL|DEBUG|FATAL)\b[:\s\]]", re.IGNORECASE)
ERROR_LINE = re.compile(r"^(?:Traceback \(most recent call last\):|[\w.]+(?:Error|Exception):|[^:]+: error:)")


def launcher_command(kind, output, values):
    if kind == "demo":
        return [sys.executable, str(research.AC / "run_offline_example.py"), "--output-dir", str(output)]
    if kind == "smoke":
        return ["make", "test-smoke", f"PYTHON={sys.executable}"]
    return [sys.executable, str(research.AC / "run_pipeline.py"),
            "--input", str(research.local_path(values["panel"])),
            "--calendar", str(research.local_path(values["calendar"])),
            "--output-dir", str(output), "--require-explicit-label-dates", "--dry-run",
            "--allow-feature-warmup-sessions", str(values["warmup_sessions"]),
            *research.option_args(values, (*research.DATE_KEYS, "admission_sessions", "min_train_sessions",
                                           "maintenance_days", "cost_rate", "configs"))]


def launcher_info(values):
    output = research.OUTPUTS / "cli-offline-example"
    return {"cwd": str(research.ROOT), "limit": 1, "platform": sys.platform, "python": sys.executable,
            "tasks": {kind: {"command": shlex.join(launcher_command(kind, output, values)),
                             "output": str(output) if kind == "demo" else None} for kind in LAUNCHERS},
            "preflight": research.data_status(values)}


def log_level(message):
    if ERROR_LINE.match(message):
        return "ERROR"
    # Recognize logging prefixes. An ordinary reference to an error inside a message is not a severity.
    match = OUTPUT_LEVEL.search(message[:72])
    if not match or not re.fullmatch(r"[\s\d:T,.+\-Z/\[\](\]]*", message[:match.start()]):
        return "OUTPUT"
    return {"WARNING": "WARN", "CRITICAL": "ERROR", "FATAL": "ERROR"}.get(match[1].upper(), match[1].upper())


def terminal_records(path):
    try:
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.endswith("\n"):
                    break
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("message"), str):
                    yield row
    except OSError:
        return


def job_records(uid, job):
    path = execution_directory(uid) / "logs.jsonl"
    if path.is_file():
        return terminal_records(path)
    return iter(job.get("records") or ({"message": line, "level": "OUTPUT"} for line in job.get("lines", [])))


def search_logs(uid, job, query, level):
    recent = deque(maxlen=LOG_TAIL)
    query = query.casefold()
    total = matched = 0
    for row in job_records(uid, job):
        total += 1
        if (not level or row.get("level") == level) and query in row["message"].casefold():
            recent.append(row)
            matched += 1
    return {"records": list(recent), "matched": matched, "total": total}


def plain_log(row):
    timestamp = row.get("time")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(timestamp)) if isinstance(timestamp, (int, float)) and math.isfinite(timestamp) else "—"
    return f'{stamp} {row.get("level", "OUTPUT"):6} {row["message"]}\n'


def write_status(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def follow_pipeline(path, done, log):
    """Read newly written pipeline events and child logs without changing CLI output."""
    offsets = {}

    def read_new(file, final):
        if file.is_symlink():
            return
        try:
            with file.open("rb") as stream:
                stream.seek(offsets.get(file, 0))
                while raw := stream.readline():
                    if not final and not raw.endswith(b"\n"):
                        break
                    offsets[file] = stream.tell()
                    yield raw.decode("utf-8", errors="replace").rstrip("\r\n")
        except OSError:
            return

    while True:
        final = done.is_set()
        for line in read_new(path / "events.jsonl", final):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or not isinstance(event.get("name"), str):
                continue
            if event.get("event") == "step_started":
                log(f'开始阶段 {event["name"]}', "INFO")
            elif event.get("event") == "step_finished":
                code = event.get("returncode")
                log(f'阶段 {event["name"]} 已退出（退出码 {code}）', "INFO" if code == 0 else "ERROR")
        for file in sorted((path / "logs").glob("*.log")):
            for line in read_new(file, final):
                log(f"[{file.stem}] {line}", log_level(line))
        if final:
            return
        done.wait(.25)


def execution_directory(uid):
    return research.OUTPUTS / ".execution" / uid


def legacy_entry(uid):
    for kind in ("miner", "backtest"):
        saved = research.read_json(research.OUTPUTS / uid / (kind + "-status.json"), None)
        if isinstance(saved, dict) and saved.get("status") in ("passed", "failed", "cancelled"):
            return {**saved, "id": uid, "kind": kind}
    saved = backtest_lab.study(research.OUTPUTS / uid)
    if saved and saved.get("job") and saved["job"]["status"] == "passed":
        return {**saved["job"], "name": saved.get("name"), "kind": "backtest", "id": uid}
    return None


class Resources:
    def __init__(self):
        self.lock = threading.Lock()
        self.previous = None

    def sample(self):
        cpu = None
        try:
            with Path("/proc/stat").open() as stream:
                fields = [int(value) for value in stream.readline().split()[1:9]]
            current = (sum(fields), fields[3] + fields[4])
            with self.lock:
                previous, self.previous = self.previous, current
                if previous and current[0] > previous[0]:
                    cpu = max(0, min(1, 1 - (current[1] - previous[1]) / (current[0] - previous[0])))
        except (OSError, ValueError, IndexError):
            pass
        memory = None
        try:
            with Path("/proc/meminfo").open() as stream:
                values = {line.split(":")[0]: int(line.split()[1]) * 1024
                          for line in stream if line.startswith(("MemAvailable:", "MemTotal:"))}
            memory = {"total": values["MemTotal"], "used": values["MemTotal"] - values["MemAvailable"]}
        except (OSError, ValueError, KeyError, IndexError):
            pass
        usage = shutil.disk_usage(research.ROOT)
        return {"cpu": cpu, "memory": memory, "disk": {"total": usage.total, "used": usage.used},
                "sampled_at": time.time()}


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}
        self.processes = {}
        self.closing = False

    @staticmethod
    def snapshot(entry):
        return {**entry, "lines": list(entry["lines"]), "records": list(entry["records"])}

    def list(self):
        with self.lock:
            entries = [{**self.metadata(entry), "lines": list(entry["lines"])}
                       for entry in reversed(self.entries.values())]
        for entry in entries:
            self.progress(entry)
        return entries

    @staticmethod
    def progress(entry):
        output = research.OUTPUTS / entry["id"]
        if entry.get("output"):
            entry["output_available"] = output.is_dir()
        if entry["kind"] == "backtest":
            entry["backtest_progress"] = backtest_lab.progress(output / "backtest")
            entry["progress"] = entry["backtest_progress"]["lines"]
        if entry["kind"] == "demo":
            entry["demo_progress"] = backtest_lab.progress(output / "pipeline")["phase"]
        if entry["kind"] == "miner" and entry["status"] == "passed":
            entry["library"] = research.library_id(output / "miner")

    def history(self):
        with self.lock:
            entries = {uid: self.metadata(entry) for uid, entry in self.entries.items()}
        archived = research.OUTPUTS / ".execution"
        for path in archived.glob("*/status.json"):
            uid = path.parent.name
            if uid not in entries and re.fullmatch("[0-9a-f]{12}", uid):
                entry = research.read_json(path, None)
                if isinstance(entry, dict):
                    if entry.get("status") == "running":
                        entry.update(status="interrupted", cancel_requested=False)
                    entries[uid] = entry
        for pattern in ("*/miner-status.json", "*/backtest-status.json", "*/backtest/status.json"):
            for path in research.OUTPUTS.glob(pattern):
                uid = path.relative_to(research.OUTPUTS).parts[0]
                if uid not in entries and re.fullmatch("[0-9a-f]{12}", uid) and (entry := legacy_entry(uid)):
                    entries[uid] = {key: value for key, value in entry.items() if key != "lines"}
        return sorted(entries.values(), key=lambda row: row.get("started") or row.get("finished") or 0, reverse=True)

    def detail(self, uid):
        with self.lock:
            entry = self.entries.get(uid)
            if entry:
                current = self.snapshot(entry)
            else:
                current = None
        if current is not None:
            self.progress(current)
            return current
        path = execution_directory(uid)
        saved = research.read_json(path / "status.json", None)
        if isinstance(saved, dict):
            if saved.get("status") == "running":
                saved.update(status="interrupted", cancel_requested=False)
            saved["records"] = list(deque(terminal_records(path / "logs.jsonl"), maxlen=LOG_TAIL))
            # Count on read when the service stopped before writing terminal metadata.
            if saved["status"] == "interrupted":
                saved["log_count"] = sum(1 for _ in terminal_records(path / "logs.jsonl"))
            saved["lines"] = [row["message"] for row in saved["records"]]
            self.progress(saved)
            return saved
        return legacy_entry(uid)

    @staticmethod
    def metadata(entry):
        return {key: value for key, value in entry.items() if key not in ("lines", "records")}

    @staticmethod
    def signal_process(process, force=False):
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
            elif force:
                process.kill()
            else:
                process.terminate()
        except ProcessLookupError:
            pass

    def cancel(self, uid, kind=None):
        with self.lock:
            entry = self.entries.get(uid)
            if not entry or entry["status"] != "running" or (kind and entry["kind"] != kind):
                raise RuntimeError("这项任务已结束或不属于当前服务。")
            if entry["cancel_requested"]:
                return
            process = self.processes.get(uid)
            if process is not None and process.poll() is not None:
                raise RuntimeError("这项任务已经结束。")
            entry["cancel_requested"] = True
            if process is not None:
                self.stop_process(uid, process)

    def shutdown(self):
        with self.lock:
            self.closing = True
            active = [uid for uid, entry in self.entries.items() if entry["status"] == "running"]
        for uid in active:
            try:
                self.cancel(uid)
            except RuntimeError:
                pass
        deadline = time.monotonic() + 6
        while active and time.monotonic() < deadline:
            with self.lock:
                if not any(self.entries[uid]["status"] == "running" for uid in active):
                    return
            time.sleep(.05)

    def stop_process(self, uid, process):
        self.signal_process(process)

        def force_if_active():
            with self.lock:
                if self.processes.get(uid) is process:
                    self.signal_process(process, force=True)

        timer = threading.Timer(4, force_if_active)
        timer.daemon = True
        timer.start()

    def start(self, kind, payload, settings, *, pair_store=None):
        with self.lock:
            if self.closing:
                raise RuntimeError("执行服务正在关闭。")
            pair = None
            if kind == "pair-evaluation":
                pair = {key: payload[key] for key in ("session_id", "evaluation_id")}
                for entry in self.entries.values():
                    if entry.get("pair") == pair and entry["status"] == "running":
                        return entry["id"]
            if any(entry["status"] == "running" for entry in self.entries.values()):
                raise RuntimeError("已有任务在运行，请等待完成。")
            uid = secrets.token_hex(6)
            output = research.OUTPUTS / uid
            values, api_key = settings.snapshot()
            if pair is not None:
                command = [sys.executable, str(research.AC / "run_research_session.py"),
                           "--store", str(pair_store), "evaluate", pair["session_id"], pair["evaluation_id"]]
                env, redactions = {}, [api_key] if api_key else []
            elif kind in ("miner", "backtest"):
                command, env, redactions = research.prepare_job(kind, payload, output, values, api_key)
            else:
                if kind == "preflight" and not all(research.local_path(values[key]).is_file() for key in ("panel", "calendar")):
                    raise ValueError("未找到特征面板或交易日历，请先在数据管理检查路径。")
                command, env, redactions = launcher_command(kind, output, values), {}, []
            directory = execution_directory(uid)
            directory.mkdir(parents=True, exist_ok=False)
            entry = {
                "id": uid, "kind": kind, "status": "running", "started": time.time(), "finished": None,
                "exit_code": None, "pid": None, "cancel_requested": False, "log_count": 0, "error_count": 0,
                "lines": deque(maxlen=LOG_TAIL), "records": deque(maxlen=LOG_TAIL),
                "command": shlex.join(command), "cwd": str(research.ROOT),
                "output": str(output.relative_to(research.ROOT)) if kind in ("demo", "miner", "backtest") else None,
                "download": True,
            }
            if kind == "miner":
                entry["miner_progress"] = {"phase": "prepare"}
            if pair is not None:
                entry["pair"] = pair
            if kind == "backtest":
                entry["name"] = payload.get("name", "策略回测").strip()
            write_status(directory / "status.json", self.metadata(entry))
            if len(self.entries) == 20:
                del self.entries[next(iter(self.entries))]
            self.entries[uid] = entry
        threading.Thread(target=self.run, args=(entry, command, env, redactions, directory), daemon=True).start()
        return uid

    def run(self, entry, command, env, redactions, directory):
        uid = entry["id"]
        mining = entry["kind"] == "miner"

        def log(line, level=None):
            for secret in redactions:
                line = line.replace(secret, "[已隐藏]")
            message = line.rstrip("\r\n")
            record = {"time": time.time(), "level": level or log_level(message), "message": message}
            with self.lock:
                entry["records"].append(record)
                entry["lines"].append(message[:2000])
                entry["log_count"] += 1
                if record["level"] == "ERROR":
                    entry["error_count"] += 1
                try:
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                except OSError as error:
                    entry["archive_error"] = f"无法写入完整日志：{error}"

        code, process = 1, None
        try:
            with (directory / "logs.jsonl").open("x", encoding="utf-8", buffering=1) as stream:
                done, follower = threading.Event(), None
                pipeline = {"demo": "pipeline", "backtest": "backtest"}.get(entry["kind"])
                if pipeline:
                    follower = threading.Thread(target=follow_pipeline,
                                                args=(research.OUTPUTS / uid / pipeline, done, log), daemon=True)
                    follower.start()
                try:
                    with subprocess.Popen(command, cwd=research.ROOT, stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=os.name == "posix",
                                          env={**os.environ, **env, "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"},
                                          encoding="utf-8", errors="replace") as process:
                        with self.lock:
                            self.processes[uid] = process
                            entry["pid"] = process.pid
                            if entry["cancel_requested"]:
                                self.stop_process(uid, process)
                        log(f"已启动进程 PID {process.pid}", "INFO")
                        for line in process.stdout:
                            if mining and line.startswith("ALPHAX_MINER_PROGRESS "):
                                try:
                                    progress = json.loads(line.removeprefix("ALPHAX_MINER_PROGRESS "))
                                except ValueError:
                                    progress = None
                                if isinstance(progress, dict) and progress.get("phase") in ("prepare", "generate", "evaluate", "publish"):
                                    with self.lock:
                                        entry["miner_progress"] = progress
                                    continue
                            log(line)
                        code = process.wait()
                except OSError as error:
                    log(str(error), "ERROR")
                finally:
                    done.set()
                    if follower is not None:
                        follower.join()
                if entry["cancel_requested"]:
                    log(f"任务进程已退出（退出码 {code}）", "INFO")
                elif code != 0:
                    log(f"进程退出（退出码 {code}）", "ERROR")
                else:
                    log("进程正常退出（退出码 0）", "INFO")
        except OSError as error:
            with self.lock:
                entry["archive_error"] = f"无法写入完整日志：{error}"
        finally:
            with self.lock:
                cancelled = entry["cancel_requested"]
                if cancelled and process is not None and os.name == "posix":
                    self.signal_process(process, force=True)
                entry.update(status="cancelled" if cancelled else "passed" if code == 0 else "failed",
                             exit_code=code, finished=time.time())
                self.processes.pop(uid, None)
                try:
                    write_status(directory / "status.json", self.metadata(entry))
                    if entry["kind"] in ("miner", "backtest"):
                        legacy_dir = research.OUTPUTS / uid
                        write_status(legacy_dir / (entry["kind"] + "-status.json"),
                                     {**self.metadata(entry), "lines": list(entry["lines"])})
                except OSError as error:
                    entry["archive_error"] = f"无法保存任务记录：{error}"
