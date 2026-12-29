"""Safe, atomic JSON storage for the user's controller list."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from src.core.models import ControllerProfile, utc_now_iso
from src.core.paths import config_file

SCHEMA_VERSION = 1


class StorageError(RuntimeError):
    """Raised when the controller file cannot be read or written safely."""


class ControllerStore:
    """Thread-safe repository backed by a single JSON document."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = Path(path) if path is not None else config_file()
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> list[ControllerProfile]:
        with self._lock:
            if not self._path.exists():
                return []
            try:
                raw = self._path.read_text(encoding="utf-8")
            except OSError as exc:
                raise StorageError(f"No se pudo leer {self._path.name}: {exc}") from exc
            if not raw.strip():
                return []
            try:
                document = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise StorageError(
                    f"{self._path.name} no contiene JSON válido (línea {exc.lineno})."
                ) from exc
            return self._parse_document(document)

    def save(self, controllers: Sequence[ControllerProfile]) -> None:
        with self._lock:
            self._validate_unique(controllers)
            payload: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "updated_at": utc_now_iso(),
                "controllers": [controller.to_dict() for controller in controllers],
            }
            text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
            tmp_path = self._path.with_name(
                f".{self._path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with tmp_path.open("w", encoding="utf-8", newline="\n") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_path, self._path)
            except OSError as exc:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                raise StorageError(f"No se pudo guardar {self._path.name}: {exc}") from exc

    def add(self, profile: ControllerProfile) -> list[ControllerProfile]:
        with self._lock:
            controllers = self.load()
            if any(item.id == profile.id for item in controllers):
                raise StorageError("Ya existe un mando con ese identificador.")
            if any(item.mac == profile.mac for item in controllers):
                raise StorageError(
                    f"El mando {profile.mac} ya está registrado como «{self._alias_for(controllers, profile.mac)}»."
                )
            controllers.append(profile)
            self.save(controllers)
            return controllers

    def update(self, profile: ControllerProfile) -> list[ControllerProfile]:
        with self._lock:
            controllers = self.load()
            for index, item in enumerate(controllers):
                if item.id == profile.id:
                    for other in controllers:
                        if other.id != profile.id and other.mac == profile.mac:
                            raise StorageError(
                                f"La dirección {profile.mac} ya pertenece a otro mando."
                            )
                    controllers[index] = profile
                    self.save(controllers)
                    return controllers
            raise StorageError("El mando que intentas actualizar ya no está en la lista.")

    def delete(self, controller_id: str) -> list[ControllerProfile]:
        with self._lock:
            controllers = self.load()
            remaining = [item for item in controllers if item.id != controller_id]
            if len(remaining) == len(controllers):
                raise StorageError("El mando que intentas eliminar ya no está en la lista.")
            self.save(remaining)
            return remaining

    def quarantine_corrupt(self) -> Path | None:
        """Move an unreadable file aside so the app can start with a clean list."""

        with self._lock:
            if not self._path.exists():
                return None
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = self._path.with_name(f"controllers.corrupt-{stamp}.json")
            counter = 1
            while backup.exists():
                backup = self._path.with_name(f"controllers.corrupt-{stamp}-{counter}.json")
                counter += 1
            try:
                os.replace(self._path, backup)
            except OSError:
                return None
            return backup

    def _parse_document(self, document: Any) -> list[ControllerProfile]:
        if not isinstance(document, dict):
            raise StorageError("La raíz de controllers.json debe ser un objeto JSON.")
        version = document.get("schema_version", SCHEMA_VERSION)
        if not isinstance(version, int) or version > SCHEMA_VERSION:
            raise StorageError(
                f"Versión de esquema no soportada: {version!r}. Actualiza Super Connect."
            )
        raw_controllers = document.get("controllers", [])
        if not isinstance(raw_controllers, list):
            raise StorageError("El campo 'controllers' debe ser una lista.")
        controllers: list[ControllerProfile] = []
        for index, raw in enumerate(raw_controllers, start=1):
            try:
                controllers.append(ControllerProfile.from_dict(raw))
            except (ValueError, TypeError) as exc:
                raise StorageError(f"Entrada {index} no válida: {exc}") from exc
        self._validate_unique(controllers)
        return controllers

    @staticmethod
    def _validate_unique(controllers: Sequence[ControllerProfile]) -> None:
        ids: set[str] = set()
        macs: set[str] = set()
        for controller in controllers:
            if controller.id in ids:
                raise StorageError(f"Identificador duplicado: {controller.id}.")
            if controller.mac in macs:
                raise StorageError(f"Dirección MAC duplicada: {controller.mac}.")
            ids.add(controller.id)
            macs.add(controller.mac)

    @staticmethod
    def _alias_for(controllers: Sequence[ControllerProfile], mac: str) -> str:
        for controller in controllers:
            if controller.mac == mac:
                return controller.alias
        return mac
