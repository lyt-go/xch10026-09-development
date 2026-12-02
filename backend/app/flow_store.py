"""归档借阅全流程的耐久状态文档。

业务 Saga（版本备份回执、借阅单、外检补发、接入确认、发送重试）需要跨进程重启
保持同一编号与收件方，因此把整份流程文档保存在后端 runtime 目录下的 JSON 文件中：

- 进程内用 RLock 串行化读改写；
- 跨进程用 fcntl 排他锁保护；
- 写入走临时文件 + os.replace 原子替换，避免读到半截 JSON。

与 ``app.store`` 的模块 JSON 仓库相互独立（不同文件、不同锁），
所以可以在通用模块事务内安全调用流程引擎，不会与 SQLite 写锁互锁。
"""
from __future__ import annotations

import fcntl
import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "runtime" / "archive_flow_saga.json"


class JsonDocStore:
    """单文档 JSON 仓库：``mutate`` 在锁内完成 读取-修改-原子写回。"""

    def __init__(self, path: str | Path | None = None, seed: Callable[[], dict[str, Any]] | None = None):
        env_path = os.environ.get("ARCHIVE_FLOW_STORE")
        self.path = Path(path or env_path or DEFAULT_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self._thread_lock = threading.RLock()
        self._seed = seed
        if not self.path.exists():
            doc = self._seed() if self._seed else {}
            self._write_locked(doc)

    def _load(self) -> dict[str, Any]:
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            doc = self._seed() if self._seed else {}
            self._write_locked(doc)
            return doc

    def _write_locked(self, doc: dict[str, Any]) -> None:
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False, indent=2, sort_keys=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def read(self) -> dict[str, Any]:
        """读取当前文档的深拷贝，调用方可自由修改返回对象（不会回写）。"""
        with self._thread_lock:
            return json.loads(json.dumps(self._load(), ensure_ascii=False))

    @contextmanager
    def transaction(self) -> Iterator[dict[str, Any]]:
        """在跨进程 + 进程内锁内取出文档；with 块正常结束后原子写回。

        块内对 ``doc`` 的原地修改会被持久化；抛异常则放弃本次修改。
        """
        with self._thread_lock:
            with self._lock_path.open("w", encoding="utf-8") as lock_fh:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
                doc = self._load()
                try:
                    yield doc
                except BaseException:
                    raise
                else:
                    self._write_locked(doc)
                finally:
                    fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)

    def mutate(self, fn: Callable[[dict[str, Any]], Any]) -> Any:
        """在一个事务里执行 ``fn(doc)`` 并返回其结果。"""
        with self.transaction() as doc:
            return fn(doc)
