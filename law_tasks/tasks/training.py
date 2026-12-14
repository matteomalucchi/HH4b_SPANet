"""Training of a SPANet model, either on HTCondor or interactively."""

import importlib.util
import os
import time

import luigi

from law_tasks.base import ModelTask

#: HTCondor job status codes
JOB_STATUS = {
    1: "idle",
    2: "running",
    3: "removed",
    4: "completed",
    5: "held",
    6: "transferring output",
    7: "suspended",
}


def _condor_submitter(repo_dir):
    """Import ``jobs/submit_to_condor.py`` without requiring it to be a package."""
    path = os.path.join(repo_dir, "jobs", "submit_to_condor.py")
    spec = importlib.util.spec_from_file_location("spanet_submit_to_condor", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Training(ModelTask):
    """Train the model described by the options file.

    An already trained ``version_N`` directory is adopted instead of starting a
    new training, unless ``--overwrite`` is given: then the model is trained
    again, into a new ``version_N``.  A job of a previous submission that is
    still in the queue is picked up and waited for.
    """

    #: a training is data: --overwrite-plots leaves it alone
    produces_data = True

    job_config = luigi.Parameter(
        default="jobs/config/training_1gpu_1d.yaml",
        description="condor job configuration; default: jobs/config/training_1gpu_1d.yaml",
    )
    ngpu = luigi.IntParameter(
        default=0,
        significant=False,
        description="number of GPUs requested to condor, overriding the one of "
        "--job-config; default: 0, i.e. the one of --job-config",
    )
    ncpu = luigi.IntParameter(
        default=0,
        significant=False,
        description="number of CPUs requested to condor, overriding the one of "
        "--job-config; default: 0, i.e. the one of --job-config",
    )
    memory = luigi.IntParameter(
        default=0,
        significant=False,
        description="memory in MB requested to condor, overriding the one of "
        "--job-config; default: 0, i.e. the one of --job-config, or the "
        "default of the slot when it has none",
    )
    checkpoint = luigi.Parameter(
        default="",
        description="checkpoint to restore weights and optimizer state from; "
        "default: empty",
    )
    train_args = luigi.Parameter(
        default="",
        description="additional arguments forwarded to spanet.train; default: empty",
    )
    local_training = luigi.BoolParameter(
        default=False,
        description="run the training in the current session instead of "
        "submitting it to HTCondor; default: False",
    )
    no_wait = luigi.BoolParameter(
        default=False,
        significant=False,
        description="submit the training and stop instead of waiting for the "
        "condor job to finish; default: False",
    )
    poll_interval = luigi.IntParameter(
        default=300,
        significant=False,
        description="seconds between two condor status queries; default: 300",
    )
    max_wait_hours = luigi.FloatParameter(
        default=72.0,
        significant=False,
        description="give up waiting for the condor job after this many hours; "
        "default: 72",
    )
    max_query_failures = luigi.IntParameter(
        default=24,
        significant=False,
        description="consecutive failed condor status queries tolerated while "
        "waiting (the schedd is regularly unreachable for a while); default: "
        "24, i.e. 2 hours at the default --poll-interval",
    )

    def output(self):
        return self.marker("training.json")

    # -- condor helpers ----------------------------------------------------

    def _query(self, constraint, projection, attempts=5, delay=60):
        """``schedd.query`` that survives the transient failures of the schedd.

        A query fails now and then with errors like 'SECMAN:2007:Read failure
        during security negotiation', which say nothing about the job.
        """
        import htcondor

        for attempt in range(1, attempts + 1):
            try:
                return htcondor.Schedd().query(
                    constraint=constraint, projection=projection
                )
            except Exception as error:
                if attempt == attempts:
                    raise
                self.publish_message(
                    "condor query failed ({}), retrying in {} s".format(error, delay)
                )
                time.sleep(delay)

    def _queued_jobs(self):
        """Cluster ids of jobs of this training that are still in the queue."""
        jobs = self._query(
            constraint='Owner == "{}"'.format(os.environ.get("USER", "")),
            projection=["ClusterId", "JobStatus", "Out"],
        )
        # the date prefix of the directory is not known for a job that was
        # submitted on another day, so the model and the seed identify it
        tail = os.path.join("out_{}".format(self.model_key), self.seed_dir_name)
        return sorted(
            {
                int(job["ClusterId"])
                for job in jobs
                if tail in str(job.get("Out", ""))
            }
        )

    def _job_status(self, cluster_id):
        """Status string of ``cluster_id``, or ``None`` once it left the queue."""
        jobs = self._query(
            constraint="ClusterId == {}".format(cluster_id),
            projection=["JobStatus"],
            attempts=1,
        )
        if not jobs:
            return None
        return JOB_STATUS.get(int(jobs[0]["JobStatus"]), "unknown")

    def _wait_for(self, cluster_id):
        """Block until ``cluster_id`` left the queue."""
        deadline = time.time() + self.max_wait_hours * 3600
        failures = 0

        while True:
            try:
                status = self._job_status(cluster_id)
                failures = 0
            except Exception as error:
                # an unreachable schedd does not mean the job is gone: keep
                # waiting, and only give up when it stays unreachable
                failures += 1
                if failures > self.max_query_failures:
                    raise RuntimeError(
                        "condor status of job {} could not be queried {} times "
                        "in a row (last error: {}); the job may still be "
                        "running, rerun the same command to pick it up "
                        "again".format(cluster_id, failures, error)
                    )
                self.publish_message(
                    "condor query of job {} failed ({}/{}): {}; checking "
                    "again in {} s".format(
                        cluster_id,
                        failures,
                        self.max_query_failures,
                        error,
                        self.poll_interval,
                    )
                )
                time.sleep(self.poll_interval)
                continue

            if status is None:
                self.publish_message("job {} left the queue".format(cluster_id))
                return
            if status == "held":
                raise RuntimeError(
                    "condor job {} is held, inspect it with "
                    "'condor_q -better-analyze {}'".format(cluster_id, cluster_id)
                )

            if time.time() > deadline:
                raise RuntimeError(
                    "condor job {} is still '{}' after {} hours; increase "
                    "--max-wait-hours or rerun the pipeline later".format(
                        cluster_id, status, self.max_wait_hours
                    )
                )

            self.publish_message(
                "job {} is {}, checking again in {} s".format(
                    cluster_id, status, self.poll_interval
                )
            )
            time.sleep(self.poll_interval)

    def _submit(self):
        submitter = _condor_submitter(self.cfg.repo_dir)
        job_config = self.job_config
        if not os.path.isabs(job_config):
            job_config = os.path.join(self.cfg.repo_dir, job_config)

        return submitter.submit_training(
            cfg=job_config,
            options_file=os.path.relpath(self.options_path, self.cfg.repo_dir),
            log_dir=self.log_dir_rel,
            seed=self.seed,
            checkpoint=self.checkpoint or None,
            ngpu=self.ngpu or None,
            ncpu=self.ncpu or None,
            memory=self.memory or None,
            extra_args=self.train_args,
            output_dir=self.submit_base,
            basedir=self.cfg.repo_dir,
        )

    def _run_locally(self):
        script = os.path.join(self.cfg.repo_dir, "jobs", "training.sh")
        command = (
            "bash {script} -o {options} -n {run_dir} -s {seed} -g {gpus} "
            "-m {main} -e {env} -H {home} -- {extra}".format(
                script=script,
                options=self.options_path,
                run_dir=self.run_dir,
                seed=self.seed,
                gpus=1,
                main=self.cfg.spanet_main_dir,
                env=self.cfg.spanet_env_dir,
                home=os.environ["HOME"],
                extra=self.train_args,
            )
        )
        if self.checkpoint:
            command += " -cf {}".format(self.checkpoint)

        os.makedirs(self.run_dir, exist_ok=True)
        self.run_command(command, gpu=True, cwd=self.cfg.repo_dir)

    # -- run ---------------------------------------------------------------

    def run(self):
        if self.overwrite and self.model_version >= 0:
            raise RuntimeError(
                "--overwrite trains the model again, into a new version_N, "
                "which contradicts --model-version {}; drop one of the two, or "
                "use --overwrite-plots to redo what is drawn from that "
                "version".format(self.model_version)
            )

        # a job of this training still in the queue already wrote checkpoints
        # into its version_N: wait for it instead of adopting it half-trained
        waited = None
        if not self.overwrite and not self.local_training:
            queued = self._queued_jobs()
            if queued:
                cluster_id = queued[-1]
                self.publish_message(
                    "a job of this training is still in the queue (cluster {}), "
                    "waiting for it".format(cluster_id)
                )
                if self.no_wait:
                    raise RuntimeError(
                        "training job {} still in the queue, --no-wait "
                        "requested; rerun the pipeline once the job is "
                        "done".format(cluster_id)
                    )
                self._wait_for(cluster_id)
                self.forget_run_dir()
                waited = cluster_id

        existing = self.existing_versions()
        reusable = (
            self.model_version in existing
            if self.model_version >= 0
            else bool(existing)
        )

        # --overwrite-plots never reaches a training; --overwrite does, and
        # then a new version_N is what it asks for
        if reusable and not self.overwrite:
            version = self.resolve_version()
            self.publish_message(
                "reusing the trained model in {}".format(self.version_dir(version))
            )
            self._write(version, cluster_id=waited, reused=waited is None)
            return
        if waited is not None:
            raise RuntimeError(
                "condor job {} left the queue without a trained model in {}, "
                "check the condor log files there".format(waited, self.run_dir)
            )

        cluster_id = None
        if self.local_training:
            self._run_locally()
        else:
            cluster_id = self._submit()

            if self.no_wait:
                raise RuntimeError(
                    "training submitted (cluster {}), --no-wait requested; "
                    "rerun the pipeline once the job is done".format(cluster_id)
                )
            self._wait_for(cluster_id)

        # the job may have written into the directory of the day it was
        # submitted on, which is not necessarily the one guessed above
        self.forget_run_dir()

        versions = self.existing_versions()
        new = [v for v in versions if v not in existing] or versions
        if not new:
            raise RuntimeError(
                "the training did not produce any checkpoint in {}, check the "
                "condor log files there".format(self.run_dir)
            )

        self._write(new[-1], cluster_id=cluster_id, reused=False)

    def _write(self, version, cluster_id, reused):
        self.write_marker(
            self.output(),
            model_key=self.model_key,
            seed=self.seed,
            version=version,
            version_dir=self.version_dir(version),
            options_file=self.options_path,
            training_file=self.training_file,
            cluster_id=cluster_id,
            reused_existing_training=reused,
        )
