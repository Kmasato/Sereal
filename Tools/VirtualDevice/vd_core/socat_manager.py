from pathlib import Path
import subprocess
import time


class SocatManager:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self.mock_port: str | None = None
        self.user_port: str | None = None

    def start(self) -> tuple[str, str]:
        if self.process is not None:
            raise RuntimeError("Soccat is already running.")

        self.mock_port = "/tmp/vd_app"
        self.user_port = "/tmp/vd_port"

        cmd = [
            "socat",
            "-d",
            "-d",
            f"pty,raw,echo=0,link={self.mock_port}",
            f"pty,raw,echo=0,link={self.user_port}",
        ]
        self.process = subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True)
        if self.process.stderr is None:
            self.stop()
            raise RuntimeError("Failed to open stderr stream of socat.")

        time.sleep(0.5)

        return self.mock_port, self.user_port

    def stop(self) -> None:
        if self.process is not None:
            self.process.terminate()
            try:
                _ = self.process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.process.kill()
                _ = self.process.wait(timeout=2.0)
            if self.process.stderr is not None:
                self.process.stderr.close()

            self.process = None

        for port in (self.mock_port, self.user_port):
            if port is not None:
                Path(port).unlink(missing_ok=True)

        self.mock_port = None
        self.user_port = None
