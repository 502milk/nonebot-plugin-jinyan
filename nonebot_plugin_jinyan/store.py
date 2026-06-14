import asyncio
import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class MuteRecord:
    group_id: int
    user_id: int
    expire_at: float
    chunk_end_at: float
    requested_seconds: int
    last_chunk_seconds: int
    created_at: float
    updated_at: float

    @property
    def key(self) -> str:
        return f"{self.group_id}:{self.user_id}"

    def remaining_seconds(self, now: float | None = None) -> int:
        current = now if now is not None else time.time()
        return max(int(self.expire_at - current), 0)

    def expected_chunk_remaining(self, now: float | None = None) -> int:
        current = now if now is not None else time.time()
        return max(int(self.chunk_end_at - current), 0)

    @classmethod
    def from_dict(cls, payload: dict) -> "MuteRecord":
        return cls(
            group_id=int(payload["group_id"]),
            user_id=int(payload["user_id"]),
            expire_at=float(payload["expire_at"]),
            chunk_end_at=float(payload.get("chunk_end_at", payload["expire_at"])),
            requested_seconds=int(payload.get("requested_seconds", 0)),
            last_chunk_seconds=int(payload.get("last_chunk_seconds", 0)),
            created_at=float(payload.get("created_at", time.time())),
            updated_at=float(payload.get("updated_at", time.time())),
        )

    def to_dict(self) -> dict:
        return asdict(self)


class JsonStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = asyncio.Lock()
        self._records: dict[str, MuteRecord] = {}

    async def load(self) -> None:
        async with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if not self.path.exists():
                self._records = {}
                await self._write_unlocked()
                return
            raw_text = self.path.read_text(encoding="utf-8").strip()
            if not raw_text:
                self._records = {}
                await self._write_unlocked()
                return
            payload = json.loads(raw_text)
            records = payload.get("records", []) if isinstance(payload, dict) else []
            self._records = {}
            for item in records:
                record = MuteRecord.from_dict(item)
                self._records[record.key] = record

    async def list_records(self) -> list[MuteRecord]:
        async with self._lock:
            return list(self._records.values())

    async def list_group_records(self, group_id: int) -> list[MuteRecord]:
        async with self._lock:
            return [record for record in self._records.values() if record.group_id == group_id]

    async def get(self, group_id: int, user_id: int) -> MuteRecord | None:
        async with self._lock:
            return self._records.get(f"{group_id}:{user_id}")

    async def upsert(self, record: MuteRecord) -> None:
        async with self._lock:
            self._records[record.key] = record
            await self._write_unlocked()

    async def delete(self, group_id: int, user_id: int) -> None:
        async with self._lock:
            self._records.pop(f"{group_id}:{user_id}", None)
            await self._write_unlocked()

    async def _write_unlocked(self) -> None:
        payload = {
            "version": 1,
            "records": [record.to_dict() for record in self._records.values()],
        }
        temp_path = self.path.with_suffix(f"{self.path.suffix}.tmp")
        temp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp_path.replace(self.path)