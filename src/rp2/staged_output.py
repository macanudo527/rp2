# Copyright 2026 eprbell
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import os
import shutil
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp
from typing import Iterable, List, NamedTuple

from rp2.logger import LOGGER


# A file moved by StagedOutput.publish(): undoing it moves the file back.
class _Move(NamedTuple):
    source: Path
    destination: Path


# The output directory of a run of the command line. The report generators write the reports of the run in a staging directory inside the
# output directory, and the reports are moved into the output directory only when all of them are written: if a generator fails, the output
# directory stays as it was, without missing, half-written, or a mix of old and new reports. Example: if the third report generator of a run
# fails, the two reports already written are discarded with the staging directory, and the reports of the earlier run stay in place.
# Files that are records the user may have to keep (see AbstractReportGenerator.get_kept_output_file_paths()) are never deleted or
# overwritten: if an earlier run left one, it's renamed with the time it was written. Example: crypto_example_fifo_opening_allocation.ods,
# written by an earlier run on December 8th, 2026 at 01:02:03, becomes crypto_example_fifo_opening_allocation_2026-12-08_010203.ods, and the
# file of this run takes its name. If this run doesn't write that file (e.g. its report ends before the switch to per-wallet application),
# the earlier file is renamed all the same, so that the output directory doesn't mix it with the reports of this run.
class StagedOutput:
    def __init__(self, output_dir: Path) -> None:
        self.__output_dir: Path = output_dir
        self.__staging_dir: Path = Path(mkdtemp(prefix=".rp2_new_reports_", dir=output_dir))
        self.__is_published: bool = False
        # True if a failed publish() couldn't put back some file: discard() then keeps the staging directory, which can contain it.
        self.__has_unrestored_files: bool = False

    # Where the report generators write the reports of this run.
    @property
    def staging_dir(self) -> Path:
        return self.__staging_dir

    # Moves the reports of this run into the output directory, and renames the files of earlier runs that must be kept (kept_file_names, in
    # the output directory). The other reports of earlier runs with the same names are replaced. Every move is undone if one fails (e.g. on
    # Windows, a report of an earlier run that is open in a spreadsheet program can't be replaced): the output directory is then as it was.
    # Returns the paths of the reports in the output directory.
    def publish(self, kept_file_names: Iterable[str]) -> List[Path]:
        staged_paths: List[Path] = sorted(self.__staging_dir.iterdir())
        # The replaced reports wait here until all the reports of this run are in place.
        replaced_dir: Path = Path(mkdtemp(prefix=".replaced_", dir=self.__staging_dir))
        moves: List[_Move] = []
        kept_moves: List[_Move] = []
        try:
            for name in sorted(set(kept_file_names)):
                path = self.__output_dir / name
                if path.exists():
                    kept_moves.append(self.__move(path, _get_kept_file_path(path), moves))
            for staged_path in staged_paths:
                path = self.__output_dir / staged_path.name
                if path.exists():
                    self.__move(path, replaced_dir / staged_path.name, moves)
                self.__move(staged_path, path, moves)
        except BaseException:
            self.__undo(moves)
            raise
        self.__is_published = True
        for move in kept_moves:
            LOGGER.info("Kept %s, written by an earlier run, as %s", move.source.name, move.destination.resolve())
        result: List[Path] = [self.__output_dir / staged_path.name for staged_path in staged_paths]
        for path in result:
            LOGGER.info("Output file: %s", path.resolve())
        shutil.rmtree(self.__staging_dir, ignore_errors=True)
        if self.__staging_dir.exists():
            LOGGER.warning("Couldn't remove %s, which contains the reports replaced by this run: it can be deleted", self.__staging_dir.resolve())
        return result

    # Removes the staging directory and the reports in it, after a failure: the output directory is as it was before the run. Nothing to do
    # after publish().
    def discard(self) -> None:
        if self.__is_published:
            return
        if self.__has_unrestored_files:
            LOGGER.error("The files that couldn't be moved back are in %s", self.__staging_dir.resolve())
            return
        shutil.rmtree(self.__staging_dir, ignore_errors=True)
        LOGGER.error("No report was written: the output directory %s is as it was before this run", self.__output_dir.resolve())

    @staticmethod
    def __move(source: Path, destination: Path, moves: List[_Move]) -> _Move:
        os.replace(source, destination)
        moves.append(_Move(source, destination))
        return moves[-1]

    def __undo(self, moves: List[_Move]) -> None:
        for move in reversed(moves):
            try:
                os.replace(move.destination, move.source)
            except OSError as exc:
                self.__has_unrestored_files = True
                LOGGER.error("Couldn't move %s back to %s: %s", move.destination.resolve(), move.source.resolve(), exc)


# The name of a kept file: its name with the time it was last written (local time, to the second), and a counter if a file with that name
# exists. Example: fifo_opening_allocation.ods written on December 8th, 2026 at 01:02:03 is kept as
# fifo_opening_allocation_2026-12-08_010203.ods (or fifo_opening_allocation_2026-12-08_010203_1.ods if that exists).
def _get_kept_file_path(path: Path) -> Path:
    stamp: str = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d_%H%M%S")
    result: Path = path.with_name(f"{path.stem}_{stamp}{path.suffix}")
    counter: int = 1
    while result.exists():
        result = path.with_name(f"{path.stem}_{stamp}_{counter}{path.suffix}")
        counter += 1
    return result
