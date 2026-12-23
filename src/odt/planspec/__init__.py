"""PlanSpec (docs/v2/PLANSPEC.md): the job file an agent writes.

- :func:`validate` — everything wrong with a plan, each with a JSON pointer;
- :func:`compile` — the plan as ``ColumnSpec``s and a run request (pure);
- :func:`load_data` — its rows, under the path rules;
  ``odt.planspec.assets`` its reference files and images;
- :func:`preview` — what it would do, without doing it;
- :func:`apply` — bring the database to what it says, gold labels included;
- :func:`capabilities` — what this build supports.

The engine does not know PlanSpec exists.
"""

from odt.planspec.checks import validate
from odt.planspec.compiler import Compiled, GoldRequest, RunRequest, compile
from odt.planspec.data import (
    LoadedData,
    SkippedFile,
    checked_file,
    data_dir,
    load_data,
    path_refusal,
    plan_roots,
)
from odt.planspec.machines import MachineChoice
from odt.planspec.previews import ColumnPreview, Need, Preview, capabilities, preview
from odt.planspec.problems import PlanError, Problem
from odt.planspec.schema import SCHEMA
from odt.planspec.submit import Applied, AppliedGold, AppliedReference, CreateRun, apply

__all__ = [
    "SCHEMA",
    "Applied",
    "AppliedGold",
    "AppliedReference",
    "ColumnPreview",
    "Compiled",
    "CreateRun",
    "GoldRequest",
    "LoadedData",
    "MachineChoice",
    "Need",
    "PlanError",
    "Preview",
    "Problem",
    "RunRequest",
    "SkippedFile",
    "apply",
    "capabilities",
    "checked_file",
    "compile",
    "data_dir",
    "load_data",
    "path_refusal",
    "plan_roots",
    "preview",
    "validate",
]
