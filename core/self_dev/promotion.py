"""
MILO Core Self-Development — Safe Production Promotion & Rollback Manager.

Implements guarded, recoverable file-level promotion:
1. Validates source and destination paths and baseline SHA-256 hashes before touching anything.
2. Creates timestamped pre-flight backups of all files to be modified with hash validation.
3. Durable write-ahead recovery journal (promotion_journal.json) persisted across process lifecycles.
4. Replaces files atomically per-file using os.replace (backed by Windows ReplaceFileW).
5. Handles partial failures with instant, non-destructive rollback.
6. Handles abrupt process terminations (crashes, os._exit, power loss) via durable journal crash recovery.
7. Strictly preserves runtime state, memory, git history, and configuration.
8. Enforces Anti-Reset guarantee: zero destructive git commands (no reset --hard, clean, stash).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("milo.self_dev.promotion")


class PromotionError(Exception):
    """Base error for promotion failures."""
    pass


class HashMismatchError(PromotionError):
    """Raised when a baseline or staged file does not match its expected hash."""
    pass


class TargetCollisionError(PromotionError):
    """Raised when an unexpected file already exists at a target create path."""
    pass


class RollbackError(PromotionError):
    """Raised when rollback fails to restore original state."""
    pass


class ConflictError(PromotionError):
    """Raised when an unexpected external file modification conflicts with recovery."""
    pass


def compute_sha256(path: Path) -> str:
    """Compute the SHA-256 hash of a file."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


class PromotionJournal:
    """
    Durable on-disk journal tracking promotion lifecycle across process boundaries.
    Flushed and atomically fsynced to disk after each filesystem mutation.
    """

    def __init__(
        self,
        journal_path: Path,
        active_pointer_path: Optional[Path] = None,
        data: Optional[Dict[str, Any]] = None,
    ):
        self.journal_path = journal_path.resolve()
        self.active_pointer_path = active_pointer_path.resolve() if active_pointer_path else None
        self.data: Dict[str, Any] = data or {}

    @classmethod
    def create(
        cls,
        backup_dir: Path,
        backup_parent: Path,
        txn_id: str,
        production_root: Path,
        staged_root: Path,
        manifest_id: Optional[str],
        baseline_hashes: Dict[str, str],
        staged_hashes: Dict[str, str],
    ) -> "PromotionJournal":
        journal_path = backup_dir / "promotion_journal.json"
        active_pointer_path = backup_parent / "active_promotion_journal.json"
        now_iso = datetime.now(timezone.utc).isoformat()

        data: Dict[str, Any] = {
            "txn_id": txn_id,
            "state": "INITIATED",
            "created_at": now_iso,
            "updated_at": now_iso,
            "production_root": str(production_root),
            "staged_root": str(staged_root),
            "backup_dir": str(backup_dir),
            "manifest_id": manifest_id,
            "baseline_hashes": baseline_hashes,
            "staged_hashes": staged_hashes,
            "created_files": [],
            "modified_files": [],
            "error": None,
        }
        journal = cls(journal_path=journal_path, active_pointer_path=active_pointer_path, data=data)
        journal._flush()
        journal._update_active_pointer()
        return journal

    @classmethod
    def load(cls, journal_path: Path, active_pointer_path: Optional[Path] = None) -> "PromotionJournal":
        with open(journal_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(journal_path=journal_path, active_pointer_path=active_pointer_path, data=data)

    def _flush(self) -> None:
        """Atomically persist journal state to disk with fsync."""
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self.data["updated_at"] = datetime.now(timezone.utc).isoformat()
        temp_fd, temp_dst = tempfile.mkstemp(dir=self.journal_path.parent, prefix="journal_tmp_")
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_dst, self.journal_path)
        except Exception:
            if os.path.exists(temp_dst):
                try:
                    os.unlink(temp_dst)
                except OSError:
                    pass
            raise

    def _update_active_pointer(self) -> None:
        """Update active transaction pointer in backup parent directory."""
        if not self.active_pointer_path:
            return
        self.active_pointer_path.parent.mkdir(parents=True, exist_ok=True)
        pointer_data = {
            "txn_id": self.data.get("txn_id"),
            "journal_path": str(self.journal_path),
            "state": self.data.get("state"),
            "updated_at": self.data.get("updated_at"),
        }
        temp_fd, temp_dst = tempfile.mkstemp(dir=self.active_pointer_path.parent, prefix="active_ptr_tmp_")
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as f:
                json.dump(pointer_data, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_dst, self.active_pointer_path)
        except Exception:
            if os.path.exists(temp_dst):
                try:
                    os.unlink(temp_dst)
                except OSError:
                    pass
            raise

    def update_state(self, state: str, error: Optional[str] = None) -> None:
        self.data["state"] = state
        if error:
            self.data["error"] = error
        self._flush()
        self._update_active_pointer()

    def record_file_created(self, rel_path: str) -> None:
        if rel_path not in self.data["created_files"]:
            self.data["created_files"].append(rel_path)
        self._flush()

    def record_file_modified(self, rel_path: str) -> None:
        if rel_path not in self.data["modified_files"]:
            self.data["modified_files"].append(rel_path)
        self._flush()


class SafePromotionManager:
    """
    Manages safe, verified, and recoverable promotion of staged files into production.
    
    Technical Honesty Notice:
    Windows NTFS ReplaceFileW provides atomic replacement per file.
    The multi-file release sequence as a whole is not atomic; it is protected
    by pre-flight validation, pre-flight backup, durable crash journaling, and
    guaranteed rollback recovery.
    """

    def __init__(
        self,
        production_root: str = r"E:\MILO",
        staged_root: str = r"E:\MILO\dev_workspaces\dev_M2_5",
    ):
        self.production_root = Path(production_root).resolve()
        self.staged_root = Path(staged_root).resolve()

    def find_incomplete_transaction(
        self,
        backup_parent_dir: Optional[Path] = None,
    ) -> Optional[Path]:
        """
        Search for any active, incomplete promotion transaction.
        Returns the Path to promotion_journal.json if an incomplete transaction is found, else None.
        """
        backup_parent = Path(backup_parent_dir or (self.production_root / "backups")).resolve()
        if not backup_parent.exists():
            return None

        # Check active pointer first
        active_ptr = backup_parent / "active_promotion_journal.json"
        if active_ptr.exists():
            try:
                with open(active_ptr, "r", encoding="utf-8") as f:
                    ptr_data = json.load(f)
                journal_path = Path(ptr_data.get("journal_path", ""))
                if journal_path.exists():
                    with open(journal_path, "r", encoding="utf-8") as f:
                        j_data = json.load(f)
                    if j_data.get("state") in ("INITIATED", "BACKUP_COMPLETED", "IN_PROGRESS", "FAILED"):
                        return journal_path
            except Exception as e:
                logger.warning(f"Error reading active promotion pointer: {e}")

        # Fallback scan of backup directories
        for p in sorted(backup_parent.glob("pre_promotion_backup_*/promotion_journal.json"), reverse=True):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    j_data = json.load(f)
                if j_data.get("state") in ("INITIATED", "BACKUP_COMPLETED", "IN_PROGRESS", "FAILED"):
                    return p
            except Exception:
                continue

        return None

    def validate_preflight(
        self,
        manifest: Dict[str, Any],
        backup_parent_dir: Optional[Path] = None,
        current_backup_dir: Optional[Path] = None,
    ) -> List[str]:
        """
        Validate all pre-flight conditions before touching production:
        - Checks for any pending incomplete transaction.
        - Every staged file exists and matches staged_sha256.
        - For MODIFY actions: production baseline exists and matches baseline_sha256.
        - For CREATE actions: production target does NOT exist.
        Returns a list of validation errors (empty if completely valid).
        """
        errors = []

        # Check for lingering incomplete promotion transaction
        incomplete_txn = self.find_incomplete_transaction(backup_parent_dir=backup_parent_dir)
        if incomplete_txn:
            # If the incomplete transaction belongs to the current backup_dir being executed, allow it
            if current_backup_dir and incomplete_txn.parent.resolve() == current_backup_dir.resolve():
                pass
            else:
                errors.append(
                    f"Incomplete promotion transaction detected at '{incomplete_txn}'. "
                    "Recovery must be executed before initiating a new promotion."
                )

        for entry in manifest.get("files", []):
            rel_path = entry["path"]
            action = entry["action"]
            staged_path = self.staged_root / rel_path
            prod_path = self.production_root / rel_path

            # Staged file check
            if not staged_path.exists():
                errors.append(f"Staged file missing: {staged_path}")
                continue

            actual_staged_hash = compute_sha256(staged_path)
            if actual_staged_hash != entry.get("staged_sha256"):
                errors.append(
                    f"Staged hash mismatch on '{rel_path}': expected {entry.get('staged_sha256')}, got {actual_staged_hash}"
                )

            # Production baseline check
            if action == "MODIFY":
                if not prod_path.exists():
                    errors.append(f"Production baseline missing for modification: {prod_path}")
                else:
                    actual_prod_hash = compute_sha256(prod_path)
                    expected_base_hash = entry.get("baseline_sha256")
                    if expected_base_hash and actual_prod_hash != expected_base_hash:
                        errors.append(
                            f"Production baseline hash mismatch on '{rel_path}': expected {expected_base_hash}, got {actual_prod_hash}"
                        )
            elif action == "CREATE":
                if prod_path.exists():
                    errors.append(f"Unexpected target file collision for CREATE action: {prod_path}")

        return errors

    def create_backup(
        self,
        manifest: Dict[str, Any],
        backup_parent_dir: Optional[Path] = None,
    ) -> Tuple[Path, Dict[str, str]]:
        """
        Create a timestamped backup of every production file that will be modified.
        Initializes durable on-disk promotion recovery journal.
        Records and verifies backup SHA-256 hashes.
        Returns (backup_dir_path, backup_hashes_dict).
        """
        now_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_parent = backup_parent_dir or (self.production_root / "backups")
        backup_dir = backup_parent / f"pre_promotion_backup_{now_str}"
        backup_dir.mkdir(parents=True, exist_ok=True)

        backup_hashes: Dict[str, str] = {}
        baseline_hashes: Dict[str, str] = {}
        staged_hashes: Dict[str, str] = {}

        for entry in manifest.get("files", []):
            rel_path = entry["path"]
            action = entry["action"]
            staged_hashes[rel_path] = entry.get("staged_sha256", "")

            if action == "MODIFY":
                prod_path = self.production_root / rel_path
                baseline_hashes[rel_path] = entry.get("baseline_sha256", "")
                backup_dest = backup_dir / rel_path
                backup_dest.parent.mkdir(parents=True, exist_ok=True)

                shutil.copy2(prod_path, backup_dest)
                b_hash = compute_sha256(backup_dest)
                backup_hashes[rel_path] = b_hash

                # Verify backup matches original
                orig_hash = compute_sha256(prod_path)
                if b_hash != orig_hash:
                    raise PromotionError(
                        f"Backup integrity verification failed for '{rel_path}': {b_hash} != {orig_hash}"
                    )

        txn_id = f"TXN_{now_str}_{os.getpid()}"
        journal = PromotionJournal.create(
            backup_dir=backup_dir,
            backup_parent=backup_parent,
            txn_id=txn_id,
            production_root=self.production_root,
            staged_root=self.staged_root,
            manifest_id=manifest.get("release_id"),
            baseline_hashes=baseline_hashes,
            staged_hashes=staged_hashes,
        )

        # Write backup manifest
        with open(backup_dir / "backup_manifest.json", "w", encoding="utf-8") as f:
            json.dump({
                "timestamp": now_str,
                "txn_id": txn_id,
                "backup_files": backup_hashes,
            }, f, indent=2)

        journal.update_state("BACKUP_COMPLETED")

        logger.info(f"Created pre-promotion backup at {backup_dir} with {len(backup_hashes)} files.")
        return backup_dir, backup_hashes

    def execute_promotion(
        self,
        manifest: Dict[str, Any],
        backup_dir: Path,
        failure_injection_point: Optional[str] = None,
        abrupt_exit_point: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Execute guarded promotion with durable write-ahead crash journaling.
        If any error occurs or failure_injection_point is triggered,
        automatically rolls back to the exact backup state.
        
        failure_injection_point values for testing:
        - 'BEFORE_FIRST': fails before any file operation
        - 'AFTER_CREATE_N': fails after creating N files
        - 'AFTER_MODIFY_N': fails after modifying N files
        
        abrupt_exit_point values for testing process crash recovery:
        - 'AFTER_CREATE_N': immediately calls os._exit(42) after creating N files
        - 'AFTER_MODIFY_N': immediately calls os._exit(42) after modifying N files
        """
        # 1. Pre-flight check
        preflight_errors = self.validate_preflight(
            manifest,
            backup_parent_dir=backup_dir.parent,
            current_backup_dir=backup_dir,
        )
        if preflight_errors:
            raise PromotionError(f"Pre-flight validation failed with {len(preflight_errors)} error(s): {preflight_errors}")

        journal_file = backup_dir / "promotion_journal.json"
        if journal_file.exists():
            journal = PromotionJournal.load(journal_file, active_pointer_path=backup_dir.parent / "active_promotion_journal.json")
        else:
            baseline_hashes = {e["path"]: e.get("baseline_sha256", "") for e in manifest.get("files", []) if e.get("action") == "MODIFY"}
            staged_hashes = {e["path"]: e.get("staged_sha256", "") for e in manifest.get("files", [])}
            journal = PromotionJournal.create(
                backup_dir=backup_dir,
                backup_parent=backup_dir.parent,
                txn_id=f"TXN_UNKNOWN_{os.getpid()}",
                production_root=self.production_root,
                staged_root=self.staged_root,
                manifest_id=manifest.get("release_id"),
                baseline_hashes=baseline_hashes,
                staged_hashes=staged_hashes,
            )

        journal.update_state("IN_PROGRESS")
        created_paths: List[Path] = []
        modified_paths: List[str] = []

        try:
            if failure_injection_point == "BEFORE_FIRST":
                raise RuntimeError("Simulated failure before first replacement.")

            # Phase 1: Create new files
            creates_done = 0
            for entry in manifest.get("files", []):
                if entry["action"] == "CREATE":
                    rel_path = entry["path"]
                    src = self.staged_root / rel_path
                    dst = self.production_root / rel_path
                    dst.parent.mkdir(parents=True, exist_ok=True)

                    # Copy to temp file in destination directory then replace
                    temp_fd, temp_dst = tempfile.mkstemp(dir=dst.parent, prefix="milo_promote_new_")
                    os.close(temp_fd)
                    shutil.copy2(src, temp_dst)
                    os.replace(temp_dst, dst)
                    created_paths.append(dst)
                    creates_done += 1

                    # Journal step on disk immediately
                    journal.record_file_created(rel_path)

                    if abrupt_exit_point == f"AFTER_CREATE_{creates_done}":
                        logger.critical(f"Abrupt process termination injected after creating {creates_done} file(s).")
                        os._exit(42)

                    if failure_injection_point == f"AFTER_CREATE_{creates_done}":
                        raise RuntimeError(f"Simulated failure after creating {creates_done} file(s).")

            # Phase 2: Atomically replace modified files
            modifies_done = 0
            for entry in manifest.get("files", []):
                if entry["action"] == "MODIFY":
                    rel_path = entry["path"]
                    src = self.staged_root / rel_path
                    dst = self.production_root / rel_path

                    temp_fd, temp_dst = tempfile.mkstemp(dir=dst.parent, prefix="milo_promote_mod_")
                    os.close(temp_fd)
                    shutil.copy2(src, temp_dst)
                    # Atomic per-file replace on Windows (ReplaceFileW)
                    os.replace(temp_dst, dst)
                    modified_paths.append(rel_path)
                    modifies_done += 1

                    # Journal step on disk immediately
                    journal.record_file_modified(rel_path)

                    if abrupt_exit_point == f"AFTER_MODIFY_{modifies_done}":
                        logger.critical(f"Abrupt process termination injected after modifying {modifies_done} file(s).")
                        os._exit(42)

                    if failure_injection_point == f"AFTER_MODIFY_{modifies_done}":
                        raise RuntimeError(f"Simulated failure after modifying {modifies_done} file(s).")

            journal.update_state("COMPLETED")
            logger.info(f"Successfully promoted {len(created_paths)} new files and {len(modified_paths)} modified files.")
            return {
                "status": "SUCCESS",
                "txn_id": journal.data.get("txn_id"),
                "created_files": [str(p) for p in created_paths],
                "modified_files": modified_paths,
                "backup_dir": str(backup_dir),
                "journal_path": str(journal.journal_path),
            }

        except Exception as ex:
            logger.error(f"Promotion failed with '{ex}'. Initiating automatic rollback...")
            rollback_report = self.execute_rollback(
                backup_dir=backup_dir,
                created_paths=created_paths,
                modified_rel_paths=modified_paths,
                journal=journal,
            )
            raise PromotionError(
                f"Promotion failed: {ex}. Automatic rollback was executed. Rollback status: {rollback_report['status']}"
            ) from ex

    def execute_rollback(
        self,
        backup_dir: Path,
        created_paths: List[Path],
        modified_rel_paths: List[str],
        journal: Optional[PromotionJournal] = None,
    ) -> Dict[str, Any]:
        """
        Execute clean, non-destructive rollback:
        1. Remove all files that were newly created.
        2. Restore all files that were modified using the backup copy via atomic os.replace.
        3. Verify all restored files match the original backup hashes.
        4. Update durable journal state to ROLLED_BACK.
        """
        errors = []
        removed_count = 0
        restored_count = 0

        # 1. Clean up created files in reverse order
        for p in reversed(created_paths):
            try:
                if p.exists():
                    p.unlink()
                    removed_count += 1
                    # Clean up empty parent directories up to production_root
                    parent = p.parent
                    while parent != self.production_root and parent.exists():
                        try:
                            parent.rmdir()
                            parent = parent.parent
                        except OSError:
                            break
            except Exception as e:
                errors.append(f"Failed to remove created file '{p}': {e}")

        # 2. Restore modified files
        for rel in modified_rel_paths:
            try:
                backup_src = backup_dir / rel
                prod_dst = self.production_root / rel
                if backup_src.exists():
                    temp_fd, temp_dst = tempfile.mkstemp(dir=prod_dst.parent, prefix="milo_rollback_")
                    os.close(temp_fd)
                    shutil.copy2(backup_src, temp_dst)
                    os.replace(temp_dst, prod_dst)

                    # Verify hash restored
                    orig_hash = compute_sha256(backup_src)
                    restored_hash = compute_sha256(prod_dst)
                    if orig_hash != restored_hash:
                        errors.append(f"Restored hash mismatch on '{rel}': {restored_hash} != {orig_hash}")
                    else:
                        restored_count += 1
                else:
                    errors.append(f"Missing backup file for restore: {backup_src}")
            except Exception as e:
                errors.append(f"Failed to restore modified file '{rel}': {e}")

        status = "ROLLBACK_SUCCESS" if not errors else "ROLLBACK_FAILED"

        if journal:
            journal.update_state("ROLLED_BACK", error="; ".join(errors) if errors else None)

        return {
            "status": status,
            "removed_created_files": removed_count,
            "restored_modified_files": restored_count,
            "errors": errors,
        }

    def recover_interrupted_transaction(
        self,
        journal_path: Optional[Path] = None,
        backup_parent_dir: Optional[Path] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Crash recovery runner. Recovers from an interrupted or crashed promotion.
        Reads the durable on-disk journal, removes any created files,
        restores modified files from backup using atomic replace,
        verifies restored SHA-256 hashes, and marks journal as ROLLED_BACK.
        
        If force=False and a modified file's hash in production does not match
        either staged or baseline (indicating an unexpected external edit),
        a ConflictError is raised and the file is archived to prevent data loss.
        
        Idempotent: if transaction is already ROLLED_BACK or COMPLETED, safely returns without damage.
        """
        if journal_path is None:
            journal_path = self.find_incomplete_transaction(backup_parent_dir=backup_parent_dir)
            if journal_path is None:
                return {
                    "status": "NOOP",
                    "message": "No active incomplete promotion transaction found.",
                }

        journal_path = Path(journal_path).resolve()
        if not journal_path.exists():
            raise PromotionError(f"Journal path does not exist: {journal_path}")

        active_ptr = journal_path.parent.parent / "active_promotion_journal.json"
        journal = PromotionJournal.load(journal_path, active_pointer_path=active_ptr)
        current_state = journal.data.get("state")

        if current_state == "ROLLED_BACK":
            return {
                "status": "ALREADY_ROLLED_BACK",
                "txn_id": journal.data.get("txn_id"),
                "message": "Transaction was already rolled back.",
            }
        if current_state == "COMPLETED":
            return {
                "status": "ALREADY_COMPLETED",
                "txn_id": journal.data.get("txn_id"),
                "message": "Transaction was already completed successfully.",
            }

        production_root = Path(journal.data.get("production_root", str(self.production_root))).resolve()
        backup_dir = Path(journal.data.get("backup_dir", "")).resolve()
        if not backup_dir.exists():
            raise PromotionError(f"Backup directory missing for recovery: {backup_dir}")

        created_files = journal.data.get("created_files", [])
        modified_files = journal.data.get("modified_files", [])
        baseline_hashes = journal.data.get("baseline_hashes", {})
        staged_hashes = journal.data.get("staged_hashes", {})

        removed_count = 0
        restored_count = 0
        errors = []

        # 1. Remove all created files in reverse order
        for rel in reversed(created_files):
            try:
                target = production_root / rel
                if target.exists():
                    target.unlink()
                    removed_count += 1
                    # Clean up empty parent directories up to production_root
                    parent = target.parent
                    while parent != production_root and parent.exists():
                        try:
                            parent.rmdir()
                            parent = parent.parent
                        except OSError:
                            break
            except Exception as e:
                errors.append(f"Failed to remove created file '{rel}': {e}")

        # 2. Restore modified files from backup
        for rel in modified_files:
            try:
                target = production_root / rel
                backup_file = backup_dir / rel
                if not backup_file.exists():
                    errors.append(f"Missing backup file for restore: {backup_file}")
                    continue

                expected_base_hash = baseline_hashes.get(rel)
                expected_staged_hash = staged_hashes.get(rel)

                if target.exists():
                    curr_hash = compute_sha256(target)
                    # Check for unexpected concurrent external edits
                    if curr_hash != expected_staged_hash and curr_hash != expected_base_hash:
                        conflict_dest = backup_dir / f"{Path(rel).name}.conflict_{int(datetime.now().timestamp())}"
                        shutil.copy2(target, conflict_dest)
                        if not force:
                            raise ConflictError(
                                f"Unexpected external modification on '{rel}' (hash {curr_hash} does not match staged {expected_staged_hash} or baseline {expected_base_hash}). Saved conflict copy to {conflict_dest}."
                            )

                temp_fd, temp_dst = tempfile.mkstemp(dir=target.parent, prefix="milo_recov_")
                os.close(temp_fd)
                shutil.copy2(backup_file, temp_dst)
                os.replace(temp_dst, target)

                restored_hash = compute_sha256(target)
                if expected_base_hash and restored_hash != expected_base_hash:
                    errors.append(f"Restored hash mismatch on '{rel}': {restored_hash} != {expected_base_hash}")
                else:
                    restored_count += 1

            except ConflictError:
                raise
            except Exception as e:
                errors.append(f"Failed to restore modified file '{rel}': {e}")

        if errors:
            journal.update_state("FAILED", error="; ".join(errors))
            raise RollbackError(f"Recovery failed with {len(errors)} error(s): {errors}")

        journal.update_state("ROLLED_BACK")
        return {
            "status": "RECOVERY_SUCCESS",
            "txn_id": journal.data.get("txn_id"),
            "removed_created_files": removed_count,
            "restored_modified_files": restored_count,
            "errors": [],
        }
