import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from time import time
from uuid import uuid4

from pydantic import Field

from ..query.models import StrictModel
from .models import Artifact, DataView, DeliveryIssue, ReportDocument, ReportFormat
from .reports import render_pdf, render_xlsx

ARTIFACT_ID = re.compile(r"[a-f0-9]{32}")
FILENAME = re.compile(r"retailinsight-[a-f0-9]{32}\.(xlsx|pdf)")
MIMES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


class ReportLimits(StrictModel):
    max_bytes: int = Field(default=5_000_000, ge=1, le=20_000_000)
    ttl_seconds: float = Field(default=3600.0, gt=0, le=604800)
    max_files: int = Field(default=40, ge=1, le=200)


class ArtifactStore:
    def __init__(self, project_root: Path, limits: ReportLimits | None = None):
        self.root = project_root.resolve()
        self.limits = limits or ReportLimits()
        self.lock = Lock()
        self.entries: dict[str, tuple[str, Artifact]] = {}

    @contextmanager
    def _directory(self):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        parent = os.open(self.root, flags)
        try:
            for directory in ("outputs", "reports"):
                try:
                    os.mkdir(directory, mode=0o700, dir_fd=parent)
                except FileExistsError:
                    pass
                next_fd = os.open(directory, flags, dir_fd=parent)
                os.close(parent)
                parent = next_fd
            yield parent
        finally:
            os.close(parent)

    def _prune(self, directory):
        cutoff = time() - self.limits.ttl_seconds
        retained = set()
        for name in os.listdir(directory):
            if not FILENAME.fullmatch(name):
                continue
            item = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if not stat.S_ISREG(item.st_mode):
                continue
            if item.st_mtime <= cutoff:
                os.unlink(name, dir_fd=directory)
            else:
                retained.add(name)
        self.entries = {
            key: entry
            for key, entry in self.entries.items()
            if entry[1].filename in retained
        }
        return len(retained)

    def export(
        self, session_id: str, data: DataView | ReportDocument, format: ReportFormat
    ) -> Artifact:
        try:
            content = {"xlsx": render_xlsx, "pdf": render_pdf}[format](data)
            if not content:
                raise DeliveryIssue("report_failed", "无法生成报告。")
            if len(content) > self.limits.max_bytes:
                raise DeliveryIssue("report_too_large", "报告超出文件大小限制。")
            identifier = uuid4().hex
            artifact = Artifact(
                artifact_id=identifier,
                filename=f"retailinsight-{identifier}.{format}",
                format=format,
                download_url=f"/artifacts/{identifier}",
            )
            with self.lock, self._directory() as directory:
                if self._prune(directory) >= self.limits.max_files:
                    raise DeliveryIssue("artifact_capacity", "已达到本地报告容量限制。")
                fd = os.open(
                    artifact.filename,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=directory,
                )
                try:
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(content)
                except OSError:
                    os.unlink(artifact.filename, dir_fd=directory)
                    raise
                self.entries[identifier] = session_id, artifact
            return artifact
        except DeliveryIssue:
            raise
        except Exception as error:
            raise DeliveryIssue("report_failed", "无法生成报告。") from error

    def read(self, session_id: str, artifact_id: str) -> tuple[Artifact, bytes, str]:
        unavailable = DeliveryIssue(
            "artifact_not_found", "报告不存在、已过期或无权访问。"
        )
        if not ARTIFACT_ID.fullmatch(artifact_id):
            raise unavailable
        try:
            with self.lock, self._directory() as directory:
                self._prune(directory)
                entry = self.entries.get(artifact_id)
                if entry is None or entry[0] != session_id:
                    raise unavailable
                artifact = entry[1]
                fd = os.open(
                    artifact.filename,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=directory,
                )
                with os.fdopen(fd, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if (
                        not stat.S_ISREG(info.st_mode)
                        or not 0 < info.st_size <= self.limits.max_bytes
                    ):
                        raise unavailable
                    content = stream.read(self.limits.max_bytes + 1)
                if not content or len(content) > self.limits.max_bytes:
                    raise unavailable
                return artifact, content, MIMES[artifact.format]
        except OSError as error:
            raise unavailable from error
