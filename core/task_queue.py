"""Thread-safe in-memory task queue for background analysis and enrichment jobs."""

from collections import deque
from datetime import datetime
import threading
import traceback
import uuid


def _now_iso():
    return datetime.now().isoformat(timespec="seconds")


def _public_job(job):
    if not job:
        return None
    return {
        "id": job["id"],
        "kind": job["kind"],
        "label": job["label"],
        "item_key": job.get("item_key"),
        "force": bool(job.get("force", False)),
        "status": job["status"],
        "stage": job.get("stage") or "",
        "stage_message": job.get("stage_message") or "",
        "created_at": job.get("created_at") or "",
        "started_at": job.get("started_at") or "",
        "finished_at": job.get("finished_at") or "",
        "result": job.get("result") or "",
        "error": job.get("error") or "",
        "meta": dict(job.get("meta") or {}),
    }


class TaskQueueManager:
    """Single-worker FIFO/reorderable task queue protecting the active running job."""

    def __init__(self, name="literature-agent-queue", recent_limit=10, auto_start=True):
        self.name = str(name or "task-queue")
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._running = None
        self._queued = []  # list of (job_dict, callable_fn, dedupe_key)
        self._recent = deque(maxlen=max(1, int(recent_limit or 10)))
        self._worker_thread = None
        self._started = False
        if auto_start:
            self.start()

    def start(self):
        with self._lock:
            if self._worker_thread is not None and self._worker_thread.is_alive():
                return
            self._started = True
            self._worker_thread = threading.Thread(
                target=self._worker_loop,
                name=self.name,
                daemon=True,
            )
            self._worker_thread.start()

    def enqueue(self, kind, label, fn, item_key=None, force=False, meta=None, dedupe_key=None):
        if not callable(fn):
            raise ValueError("Task callable fn is required")
        with self._cond:
            if dedupe_key is not None:
                if self._running is not None and self._running.get("_dedupe_key") == dedupe_key:
                    return {
                        "job": _public_job(self._running),
                        "queued": True,
                        "position": 1,
                        "already_queued": True,
                    }
                for idx, (qjob, _qfn, qdk) in enumerate(self._queued):
                    if qdk == dedupe_key:
                        pos = idx + 1 + (1 if self._running is not None else 0)
                        return {
                            "job": _public_job(qjob),
                            "queued": True,
                            "position": pos,
                            "already_queued": True,
                        }

            job = {
                "id": "job_" + uuid.uuid4().hex[:8],
                "kind": str(kind or "task"),
                "label": str(label or kind or "Task"),
                "item_key": str(item_key) if item_key else None,
                "force": bool(force),
                "status": "queued",
                "stage": "queued",
                "stage_message": "Waiting in queue",
                "created_at": _now_iso(),
                "started_at": "",
                "finished_at": "",
                "result": "",
                "error": "",
                "meta": dict(meta or {}),
                "_dedupe_key": dedupe_key,
            }
            was_busy = (self._running is not None) or (len(self._queued) > 0)
            self._queued.append((job, fn, dedupe_key))
            position = len(self._queued) + (1 if self._running is not None else 0)
            if not self._started or self._worker_thread is None or not self._worker_thread.is_alive():
                self._started = True
                self._worker_thread = threading.Thread(
                    target=self._worker_loop,
                    name=self.name,
                    daemon=True,
                )
                self._worker_thread.start()
            self._cond.notify_all()
            return {
                "job": _public_job(job),
                "queued": was_busy,
                "position": position,
                "already_queued": False,
            }

    def update_running_progress(self, job_id, stage, message):
        with self._lock:
            if self._running is None or self._running["id"] != job_id:
                return False
            self._running["stage"] = str(stage or "")
            self._running["stage_message"] = str(message or "")
            return True

    def snapshot(self):
        with self._lock:
            running = _public_job(self._running)
            queued = [_public_job(j) for j, _fn, _dk in self._queued]
            recent = [_public_job(j) for j in reversed(self._recent)]
            return {
                "running": running,
                "queued": queued,
                "recent": recent,
                "queued_count": len(queued),
                "active_count": (1 if running else 0) + len(queued),
            }

    def summary(self):
        with self._lock:
            r = self._running
            last = self._recent[-1] if self._recent else None
            return {
                "active_count": (1 if r is not None else 0) + len(self._queued),
                "queued_count": len(self._queued),
                "running_id": r["id"] if r else "",
                "running_kind": r["kind"] if r else "",
                "running_label": r["label"] if r else "",
                "running_item_key": (r.get("item_key") or "") if r else "",
                "running_stage": (r.get("stage") or "") if r else "",
                "running_message": (r.get("stage_message") or "") if r else "",
                "last_job_id": last["id"] if last else "",
                "last_job_kind": last["kind"] if last else "",
                "last_job_status": last["status"] if last else "",
                "last_job_label": last["label"] if last else "",
                "last_job_item_key": (last.get("item_key") or "") if last else "",
                "last_job_finished_at": (last.get("finished_at") or "") if last else "",
                "last_job_result": (last.get("result") or "") if last else "",
                "last_job_error": (last.get("error") or "") if last else "",
            }

    def reorder(self, job_id=None, direction=None, ordered_ids=None):
        with self._cond:
            running_id = self._running["id"] if self._running is not None else None
            if ordered_ids is not None:
                ids = [str(x).strip() for x in ordered_ids if str(x).strip()]
                if running_id and running_id in ids:
                    return False, "Cannot reorder the currently running job"
                by_id = {j["id"]: (j, fn, dk) for j, fn, dk in self._queued}
                new_q = []
                used = set()
                for jid in ids:
                    if jid in by_id and jid not in used:
                        new_q.append(by_id[jid])
                        used.add(jid)
                for item in self._queued:
                    if item[0]["id"] not in used:
                        new_q.append(item)
                self._queued = new_q
                return True, "Queue order updated"

            jid = str(job_id or "").strip()
            if not jid:
                return False, "job_id or ordered_ids is required"
            if running_id and jid == running_id:
                return False, "Cannot reorder the currently running job"
            idx = next((i for i, (j, _fn, _dk) in enumerate(self._queued) if j["id"] == jid), -1)
            if idx < 0:
                return False, "Queued job not found"
            dir_norm = str(direction or "").strip().lower()
            if dir_norm == "top":
                if idx > 0:
                    entry = self._queued.pop(idx)
                    self._queued.insert(0, entry)
                return True, "Moved job to front of queue"
            if dir_norm == "up":
                if idx > 0:
                    self._queued[idx - 1], self._queued[idx] = self._queued[idx], self._queued[idx - 1]
                return True, "Moved job up"
            if dir_norm == "down":
                if idx < len(self._queued) - 1:
                    self._queued[idx + 1], self._queued[idx] = self._queued[idx], self._queued[idx + 1]
                return True, "Moved job down"
            return False, "direction must be 'top', 'up', or 'down'"

    def cancel(self, job_id):
        jid = str(job_id or "").strip()
        if not jid:
            return False, "job_id is required"
        with self._cond:
            if self._running is not None and self._running["id"] == jid:
                return False, "Cannot cancel the currently running job"
            idx = next((i for i, (j, _fn, _dk) in enumerate(self._queued) if j["id"] == jid), -1)
            if idx < 0:
                return False, "Queued job not found"
            job, _fn, _dk = self._queued.pop(idx)
            job["status"] = "cancelled"
            job["stage"] = "cancelled"
            job["stage_message"] = "Cancelled before starting"
            job["finished_at"] = _now_iso()
            job["result"] = "Cancelled"
            self._recent.append(job)
            self._cond.notify_all()
            return True, "Queued job cancelled"

    def wait_idle(self, timeout=5.0):
        import time
        deadline = time.monotonic() + max(0.0, float(timeout or 0.0))
        with self._cond:
            while self._running is not None or self._queued:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True

    def _worker_loop(self):
        while True:
            with self._cond:
                while not self._queued:
                    self._cond.wait()
                job, fn, _dk = self._queued.pop(0)
                job["status"] = "running"
                job["stage"] = "starting"
                job["stage_message"] = "Starting..."
                job["started_at"] = _now_iso()
                self._running = job
                job_id = job["id"]

            def progress(stage, message):
                self.update_running_progress(job_id, stage, message)

            err_text = ""
            res_text = ""
            try:
                out = fn(progress)
                res_text = str(out) if out is not None else "Done"
            except Exception as exc:
                err_text = f"{type(exc).__name__}: {exc}"
                traceback.format_exc()

            with self._cond:
                job["finished_at"] = _now_iso()
                if err_text:
                    job["status"] = "failed"
                    job["stage"] = "error"
                    job["stage_message"] = err_text
                    job["error"] = err_text
                else:
                    job["status"] = "done"
                    job["stage"] = "done"
                    job["stage_message"] = res_text
                    job["result"] = res_text
                self._recent.append(job)
                self._running = None
                self._cond.notify_all()
