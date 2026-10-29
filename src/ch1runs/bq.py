"""Google BigQuery: Google's public Ethereum dataset, with what each query costs known before it is billed.

The dataset (`bigquery.dataset` in config/study.yaml, Google's Blockchain Analytics) is public; queries are
billed to the Google Cloud project named in GOOGLE_CLOUD_PROJECT (.env), at the on-demand price ($6.25 per
TiB scanned in October 2026, the first TiB each month free, per billing account). Its tables are views over
tables partitioned by month on `block_timestamp` and not clustered, so a query pays for every column it names
over every month it touches, however few rows it keeps. Three guards follow:

1. every query is dry-run first (free), and one estimated above `max_gib_per_query` is not run;
2. a command adds up the estimates of all its queries before running any, and stops above
   `max_usd_per_command` (or its `--max-usd`);
3. each job carries `maximum_bytes_billed` (its estimate plus 10%, and at least 100 MB more, but never above
   `max_gib_per_query`), so that BigQuery fails it rather than bill more.

Every job run is appended to reports/bigquery/jobs.jsonl as soon as it finishes, before its rows are
downloaded: the project, job id, bytes billed and their cost at the list price (before the free tier). A
project whose allowance is used up (one without billing, past its free TiB a month) stops the command with a
message; what was answered is kept, and the same command, under another project, carries on. A job stopped with
Ctrl-C is cancelled. The client library is optional (`pip install -r
requirements-bigquery.lock.txt`); credentials are Google's Application Default Credentials (`gcloud auth
application-default login`), kept by Google's tools outside the repository.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pyarrow as pa

log = logging.getLogger("ch1runs.bq")

GIB = 1 << 30
TIB = 1 << 40
MARGIN = 1.10              # a job may bill up to 10% above its dry run
SLACK = 100 * 1_000_000    # ... and at least 100 MB above it: BigQuery bills 10 MB at least per table read

INSTALL_HINT = "install it into the project's .venv with `pip install -r requirements-bigquery.lock.txt`"
# An allowance used up: "Quota exceeded: Your project exceeded quota for free query bytes scanned" (a project
# without billing past its free TiB a month), a custom daily quota, and the like; not "requires a quota project".
_QUOTA = re.compile(r"quota\s+exceeded|exceeded\s+(the\s+)?(custom\s+)?quota|quotaExceeded", re.I)
AUTH_HINT = ("no Google credentials found: install the gcloud CLI, run `gcloud auth application-default login`, "
             "then `gcloud auth application-default set-quota-project <project id>` (see README, BigQuery)")


@dataclass(frozen=True)
class Job:
    """What BigQuery reported about a job it ran."""

    job_id: str | None
    location: str | None
    bytes_processed: int
    bytes_billed: int
    cache_hit: bool
    started_utc: str | None
    ended_utc: str | None
    slot_ms: int | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def gib(n: int) -> float:
    return round(n / GIB, 2)


def usd(n: int, price_per_tib: float) -> float:
    return round(n / TIB * price_per_tib, 2)


def _iso(moment: dt.datetime | None) -> str | None:
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if moment else None


def _first_line(exc: Exception) -> str:
    message = getattr(exc, "message", None) or str(exc)
    return message.strip().splitlines()[0][:300] if message else type(exc).__name__


def leaves(fields, prefix: str = "") -> list[dict[str, Any]]:
    """A schema's fields that a query names directly: a record's own (not repeated) as `record.field`, at any depth;
    a repeated record, which needs UNNEST, as itself."""
    out: list[dict[str, Any]] = []
    for f in fields:
        name = prefix + f.name
        if str(f.field_type).upper() in ("RECORD", "STRUCT") and f.fields and f.mode != "REPEATED":
            out += leaves(f.fields, name + ".")
        else:
            out.append({"name": name, "type": f.field_type, "mode": f.mode})
    return out


class BigQueryRunner:
    """Queries on BigQuery through google-cloud-bigquery. The tests use a fake with the same methods."""

    def __init__(self, project: str, location: str):
        try:
            from google.cloud import bigquery
        except ImportError:
            raise SystemExit(f"the BigQuery client library is not installed: {INSTALL_HINT}") from None
        import google.auth.exceptions

        self._bq = bigquery
        self.project, self.location = project, location
        try:
            self.client = bigquery.Client(project=project, location=location)
        except google.auth.exceptions.DefaultCredentialsError:
            raise SystemExit(AUTH_HINT) from None

    @classmethod
    def from_settings(cls, settings) -> BigQueryRunner:
        cfg = settings.bigquery
        if cfg is None:
            raise SystemExit("config/study.yaml has no `bigquery:` section")
        if not cfg.project:
            raise SystemExit("GOOGLE_CLOUD_PROJECT is not set: add the id of the Google Cloud project to bill to .env "
                             "(see .env.example)")
        return cls(cfg.project, cfg.location)

    @property
    def library(self) -> str:
        return f"google-cloud-bigquery {self._bq.__version__}"

    # ------------------------------------------------------------------ helpers
    def _params(self, params: Mapping[str, Any]) -> list:
        bq, out = self._bq, []
        for name, value in params.items():
            if isinstance(value, bool):
                out.append(bq.ScalarQueryParameter(name, "BOOL", value))
            elif isinstance(value, int):
                out.append(bq.ScalarQueryParameter(name, "INT64", value))
            elif isinstance(value, dt.datetime):
                if value.tzinfo is None:
                    raise ValueError(f"query parameter {name}: naive datetime")
                out.append(bq.ScalarQueryParameter(name, "TIMESTAMP", value))
            elif isinstance(value, str):
                out.append(bq.ScalarQueryParameter(name, "STRING", value))
            elif isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value):
                out.append(bq.ArrayQueryParameter(name, "STRING", list(value)))
            else:
                raise TypeError(f"query parameter {name}: unsupported value {value!r}")
        return out

    def _call(self, fn):
        """Run `fn`, turning BigQuery's refusals (and expired credentials) into messages that say what to do. An
        allowance used up (a project without billing past its free TiB a month, or a custom quota) says how to
        carry on."""
        import google.auth.exceptions
        from google.api_core import exceptions as gx

        try:
            return fn()
        except gx.GoogleAPICallError as exc:
            if _QUOTA.search(str(exc)):
                raise SystemExit(f"BigQuery: {_first_line(exc)}. Project {self.project} has used up an allowance (in "
                                 "a project without billing, the free TiB of queries a month). The months already "
                                 "answered are kept: set GOOGLE_CLOUD_PROJECT to a project with billing (or wait for "
                                 "next month) and run the same command again; it carries on with the months "
                                 "left.") from None
            if isinstance(exc, gx.Forbidden):
                raise SystemExit(f"BigQuery refused the request: {_first_line(exc)}. Check that billing and the "
                                 f"BigQuery API are on for project {self.project}.") from None
            if isinstance(exc, gx.NotFound):
                raise SystemExit(f"BigQuery: {_first_line(exc)}. Check bigquery.dataset in config/study.yaml.") \
                    from None
            if isinstance(exc, gx.BadRequest):
                raise SystemExit(f"BigQuery rejected the query: {_first_line(exc)}") from None
            raise SystemExit(f"BigQuery: {_first_line(exc)}") from None  # among them a job stopped at its cap
        except google.auth.exceptions.RefreshError:
            raise SystemExit("the Google credentials have expired or been revoked: run "
                             "`gcloud auth application-default login` again") from None

    # ------------------------------------------------------------------ the dataset
    def tables(self, dataset: str) -> list[str]:
        return sorted(t.table_id for t in self._call(lambda: list(self.client.list_tables(dataset))))

    def describe(self, table: str) -> dict[str, Any]:
        """A table's kind (TABLE, VIEW, ...), columns, partitioning, clustering, rows and size (metadata: free). A
        view reports no partitioning, rows or size of its own: those of the tables under it are not shown. `leaves`
        names the fields a query can read, those of a record as `record.field` (`leaves`)."""
        t = self._call(lambda: self.client.get_table(table))
        part = t.time_partitioning
        return {"kind": t.table_type, "columns": [{"name": f.name, "type": f.field_type, "mode": f.mode}
                                                  for f in t.schema],
                "leaves": leaves(t.schema),
                "partitioning": f"{part.type_} on {part.field}" if part else None,
                "clustering": list(t.clustering_fields or []), "rows": t.num_rows, "bytes": t.num_bytes}

    # ------------------------------------------------------------------ queries
    def dry_run(self, sql: str, params: Mapping[str, Any]) -> int:
        """Bytes the query would scan (and be billed for); BigQuery charges nothing for a dry run."""
        cfg = self._bq.QueryJobConfig(dry_run=True, use_query_cache=False, query_parameters=self._params(params))
        job = self._call(lambda: self.client.query(sql, job_config=cfg, location=self.location))
        return int(job.total_bytes_processed or 0)

    def run(self, sql: str, params: Mapping[str, Any], *, max_bytes_billed: int, labels: Mapping[str, str],
            on_done: Callable[[Job], None] | None = None,
            on_cancel: Callable[[Job], None] | None = None) -> tuple[pa.Table, Job]:
        """Run the query, call `on_done` with the finished job (billed from then on, whether or not its rows
        arrive), then download its rows. Ctrl-C while the job runs cancels it: a job that had finished all the
        same goes to `on_done` (its rows can be fetched later), one cancelled to `on_cancel` (it may be billed
        for what it had read)."""
        cfg = self._bq.QueryJobConfig(query_parameters=self._params(params), maximum_bytes_billed=int(max_bytes_billed),
                                      labels=dict(labels))
        job = self._call(lambda: self.client.query(sql, job_config=cfg, location=self.location))
        try:
            self._call(lambda: job.result())
        except KeyboardInterrupt:
            self._interrupted(job, on_done, on_cancel)
            raise
        info = self._info(job)
        if on_done is not None:
            on_done(info)
        return self._download(job), info

    def _interrupted(self, job, on_done, on_cancel) -> None:
        try:
            job.cancel()
            job.reload()
        except Exception as exc:
            log.warning("BigQuery job %s could not be cancelled or read back (%s): check it in the Cloud console",
                        job.job_id, _first_line(exc))
            return
        info = self._info(job)
        if job.state == "DONE" and not job.error_result:
            log.warning("BigQuery job %s had finished before Ctrl-C: it is recorded, and its rows will be fetched "
                        "next time", job.job_id)
            if on_done is not None:
                on_done(info)
        else:
            log.warning("BigQuery job %s cancelled; billed %d bytes for what it had read", job.job_id,
                        info.bytes_billed)
            if on_cancel is not None:
                on_cancel(info)

    def recover(self, job_id: str, project: str | None = None) -> tuple[pa.Table, Job] | None:
        """The rows of a job that finished earlier, or None once BigQuery no longer has them (it keeps a job's
        rows for about a day) or the job failed. Any other error stops the run, so that a passing fault never
        pays for the query twice: the job's record stays for the next run. `project` is the project the job ran
        in, when it is not the current one (the credentials must still reach it)."""
        from google.api_core import exceptions as gx

        where = project or self.project

        def fetch() -> tuple[pa.Table, Job] | None:
            try:
                job = self.client.get_job(job_id, project=where, location=self.location)
                if job.error_result:
                    return None  # it failed: no rows, and BigQuery bills no failed query
                if job.state != "DONE":
                    raise SystemExit(f"BigQuery job {job_id} is still {job.state}")
                return self._download(job, explained=False), self._info(job)
            except gx.NotFound:
                return None

        try:
            return self._call(fetch)
        except SystemExit as exc:
            elsewhere = (f" It ran in project {where}: run once more with GOOGLE_CLOUD_PROJECT={where}, or use "
                         "credentials that reach it.") if where != self.project else ""
            raise SystemExit(f"could not fetch the rows of BigQuery job {job_id}, which ran before ({exc}). Its "
                             "record is kept: run the command again later, rather than pay for the query "
                             f"twice.{elsewhere}") from None

    @staticmethod
    def _info(job) -> Job:
        return Job(job_id=job.job_id, location=job.location, bytes_processed=int(job.total_bytes_processed or 0),
                   bytes_billed=int(job.total_bytes_billed or 0), cache_hit=bool(job.cache_hit),
                   started_utc=_iso(job.started), ended_utc=_iso(job.ended), slot_ms=job.slot_millis)

    def _download(self, job, *, explained: bool = True) -> pa.Table:
        """The job's rows through the Storage Read API (fast, 300 TiB a month free), else the REST API. With
        `explained` false, BigQuery's own error comes through (`recover` tells an expired job from the rest)."""
        try:
            return job.result().to_arrow(create_bqstorage_client=True)
        except Exception as exc:  # the Storage Read API's library missing, or the API off for the project
            log.warning("BigQuery Storage Read API unavailable (%s); downloading through the REST API (slower)",
                        _first_line(exc))
        if not explained:
            return job.result().to_arrow(create_bqstorage_client=False)
        return self._call(lambda: job.result().to_arrow(create_bqstorage_client=False))


class LazyRunner:
    """A BigQueryRunner made on first use, so that a command whose queries are all answered already (R13 rebuilt
    from stored answers) needs neither the library nor credentials."""

    def __init__(self, settings):
        self._settings = settings
        self._runner: BigQueryRunner | None = None

    def _get(self) -> BigQueryRunner:
        if self._runner is None:
            self._runner = BigQueryRunner.from_settings(self._settings)
        return self._runner

    def describe(self, table: str) -> dict[str, Any]:
        return self._get().describe(table)

    def dry_run(self, sql: str, params: Mapping[str, Any]) -> int:
        return self._get().dry_run(sql, params)

    def run(self, sql: str, params: Mapping[str, Any], **kw: Any) -> tuple[pa.Table, Job]:
        return self._get().run(sql, params, **kw)

    def recover(self, job_id: str, project: str | None = None) -> tuple[pa.Table, Job] | None:
        return self._get().recover(job_id, project)


class Budget:
    """The guards on what one command's queries may cost, and the record of the jobs it ran."""

    def __init__(self, cfg, reports_dir: Path, command: str, max_usd: float | None = None):
        self.cfg = cfg
        self.command = command
        self.max_query = int(cfg.max_gib_per_query * GIB)
        self.max_usd = float(cfg.max_usd_per_command if max_usd is None else max_usd)
        self.ledger = Path(reports_dir) / "bigquery" / "jobs.jsonl"

    def usd(self, n: int) -> float:
        return usd(n, self.cfg.price_usd_per_tib)

    def check_query(self, what: str, estimate: int) -> None:
        if estimate > self.max_query:
            raise SystemExit(f"{what}: its dry run estimates {gib(estimate)} GiB, above bigquery.max_gib_per_query "
                             f"({self.cfg.max_gib_per_query:g} GiB) in config/study.yaml; nothing was run")

    def check_total(self, estimates: Mapping[str, int]) -> None:
        total = sum(estimates.values())
        if self.usd(total) > self.max_usd:
            raise SystemExit(
                f"these {len(estimates)} queries would scan {gib(total)} GiB, about ${self.usd(total):,.2f} at "
                f"${self.cfg.price_usd_per_tib:g} per TiB (before the free TiB a month), above the limit of "
                f"${self.max_usd:,.2f} (bigquery.max_usd_per_command, or --max-usd); nothing was run. Run fewer "
                "months (--start-month, --end-month) or raise the limit.")

    def cap(self, estimate: int) -> int:
        """`maximum_bytes_billed` for a job whose dry run gave `estimate`."""
        return min(self.max_query, max(int(estimate * MARGIN), estimate + SLACK))

    def record(self, what: str, job: Job, **extra: Any) -> None:
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        entry = {"time_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "command": self.command,
                 "what": what, "project": self.cfg.project, **job.as_dict(),
                 "usd_at_list_price": self.usd(job.bytes_billed), **extra}
        with self.ledger.open("a") as fh:
            fh.write(json.dumps(entry, default=str) + "\n")
        log.info("%s: BigQuery job %s billed %.2f GiB (about $%.2f at list price)", what, job.job_id,
                 job.bytes_billed / GIB, self.usd(job.bytes_billed))
