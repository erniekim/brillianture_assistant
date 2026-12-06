import asyncio
import getpass
import os
import shlex
from datetime import datetime
from typing import Dict, Any, List, Optional
import multiprocessing
import i18n


class OpencodeCliService:
    def __init__(self, opencode_status_queue: Optional[multiprocessing.Queue] = None):
        self.opencode_status_queue = opencode_status_queue
        self.live_logs: List[str] = []

        # SSH connection settings (use environment variables or defaults)
        self.host_user = (
            os.getenv("HOST_MAC_USER")
            or os.getenv("MAC_USER")
            or getpass.getuser()
        )   # Mac username
        self.host_ip = os.getenv("HOST_MAC_IP", "host.docker.internal") # Address pointing to the host from Docker
        # Path of the SSH key mounted in the container (passwordless key recommended for automation)
        self.ssh_key_path = os.getenv("HOST_SSH_KEY", "/root/.ssh/opencode_agent")

    def _add_live_log(self, text: str):
        clean_text = text.strip()
        if not clean_text:
            return

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        formatted_line = f"[{timestamp}] [Opencode Host-SSH] {clean_text}"

        self.live_logs.append(formatted_line)
        if len(self.live_logs) > 100:
            self.live_logs.pop(0)

        if self.opencode_status_queue:
            try:
                self.opencode_status_queue.put(formatted_line)
            except Exception as e:
                print(i18n.localize(f"⚠️ opencode_status_queue 기록 실패: {e}", f"⚠️ Failed to write opencode_status_queue: {e}"))

    def get_latest_logs(self, tail_lines: int = 20) -> str:
        if not self.live_logs:
            return i18n.localize("현재 누적된 Opencode 로그가 없습니다.", "There are no accumulated Opencode logs.")
        return "\n".join(self.live_logs[-tail_lines:])

    async def _read_stream(self, stream, sink: Optional[List[str]] = None):
        while True:
            line = await stream.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="ignore")
            self._add_live_log(text)
            if sink is not None:
                sink.append(text.strip())

    async def execute_goal(
        self, goal: str, mode: str = "auto", model: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Execute Opencode by connecting directly via SSH from the Docker container to the host Mac shell.

        If model is specified, add the `--model provider/model` option.
        Otherwise, use the OPENCODE_MODEL environment variable.
        """
        local_workdir = os.getenv("CODE_WORK_DIR", "/workspace/coding")

        # Model: prefer the argument, otherwise use the environment variable default
        selected_model = (model or os.getenv("OPENCODE_MODEL") or "").strip()

        base_cmd = f"opencode run {shlex.quote(goal)}"
        if selected_model:
            base_cmd += f" --model {shlex.quote(selected_model)}"
        base_cmd += " --continue"

        # Remote command to run on the host Mac (leave $PATH so the remote shell expands it)
        remote_command = (
            'export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"; '
            f"cd {shlex.quote(local_workdir)} && {base_cmd}"
        )

        # Configure the SSH connection command (-i: specify key, StrictHostKeyChecking=no: skip first-connection prompt)
        # BatchMode=yes: fail immediately instead of stopping for an interactive password prompt
        ssh_options = (
            "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
            "-o BatchMode=yes -o ConnectTimeout=10"
        )
        full_command = (
            f"ssh {ssh_options} -i {shlex.quote(self.ssh_key_path)} "
            f"{shlex.quote(self.host_user)}@{shlex.quote(self.host_ip)} "
            f"{shlex.quote(remote_command)}"
        )
        
        print(i18n.localize(f"실행 명령어 (SSH): {full_command}", f"Executing command (SSH): {full_command}"))
        self._add_log_divider(i18n.localize(f"SSH 원격 작업 개시: {goal}", f"SSH remote task started: {goal}"))

        try:
            process = await asyncio.create_subprocess_shell(
                full_command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )

            stderr_lines: List[str] = []
            stdout_task = asyncio.create_task(self._read_stream(process.stdout))
            stderr_task = asyncio.create_task(self._read_stream(process.stderr, stderr_lines))

            await process.wait()
            await asyncio.gather(stdout_task, stderr_task)

            self._add_log_divider(i18n.localize(f"SSH 원격 작업 종료 (Exit Code: {process.returncode})", f"SSH remote task finished (Exit Code: {process.returncode})"))

            if process.returncode == 0:
                return {"status": "success", "error": None}

            detail = "\n".join([line for line in stderr_lines if line][-10:])

            # Exit code 255 means the SSH connection/authentication itself failed, not the remote command
            if process.returncode == 255:
                hint = i18n.localize(
                    f"SSH 연결 실패(255): 키({self.ssh_key_path})가 실제 파일인지/마운트·권한을 확인하고, "
                    f"{self.host_user}@{self.host_ip} 접속 및 맥 원격 로그인(SSH) 설정을 확인하세요.",
                    f"SSH connection failed (255): check that the key ({self.ssh_key_path}) is a real file "
                    f"with correct mount/permissions, and verify {self.host_user}@{self.host_ip} connectivity and macOS Remote Login.",
                )
                return {"status": "failed", "error": f"{hint}\n{detail}".strip()}

            error = f"Process exited with code {process.returncode}"
            if detail:
                error = f"{error}\n{detail}"
            return {"status": "failed", "error": error}

        except Exception as e:
            err_msg = i18n.localize(f"Opencode SSH 실행 중 예외 발생: {str(e)}", f"Exception during Opencode SSH execution: {str(e)}")
            self._add_live_log(err_msg)
            return {"status": "error", "error": err_msg}

    def _add_log_divider(self, title: str):
        self._add_live_log(f"==================== {title} ====================")