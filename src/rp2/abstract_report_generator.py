# Copyright 2021 eprbell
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


from datetime import date
from pathlib import Path
from typing import Dict, List

from rp2.abstract_country import AbstractCountry
from rp2.computed_data import ComputedData


class AbstractReportGenerator:
    def generate(
        self,
        country: AbstractCountry,
        years_2_accounting_method_names: Dict[int, str],
        asset_to_computed_data: Dict[str, ComputedData],
        output_dir_path: str,
        output_file_prefix: str,
        from_date: date,
        to_date: date,
        generation_language: str,
    ) -> None:
        raise NotImplementedError("Abstract method: it must be implemented in the plugin class")

    # The output files of the generator that are records the user may have to keep (e.g. the opening allocation report, which can be part
    # of the allocation records in the US). The command line never deletes or overwrites them: if an earlier run left one in the output
    # directory, it's renamed with the time it was written, whether this run writes that file or not (see StagedOutput). Returns their
    # paths for the same parameters as generate(), whether this run writes the files or not. Most reports are replaced by each run: by
    # default no file is kept.
    def get_kept_output_file_paths(  # pylint: disable=unused-argument
        self, years_2_accounting_method_names: Dict[int, str], output_dir_path: str, output_file_prefix: str
    ) -> List[Path]:
        return []

    @classmethod
    def get_name(cls) -> str:
        return f"{cls.__module__.rsplit('.', 1)[1]}"
