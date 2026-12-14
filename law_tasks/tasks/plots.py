"""Training metric, efficiency and ROC plots of a model."""

import json
import os
import shlex

import law
import luigi

from law_tasks import eventinfo, naming
from law_tasks.base import ModelTask
from law_tasks.tasks.register import RegisterModel
from law_tasks.tasks.training import Training

#: what efficiency_studies.py and ROC_plots.py print when the files hold no
#: event of what the plot asks for -- a ZZ/ZH efficiency of a training without
#: those samples, or a signal region ROC of files without the Higgs masses.
#: That is not a failure: the plot is reported as not made and the pipeline
#: carries on (utils/performance/efficiency_functions.py holds the same
#: string).
MISSING_SAMPLES = "MISSING SAMPLES"


#: the reason recorded for a plot whose script stopped with MISSING_SAMPLES
MISSING_SAMPLES_REASON = "the samples or inputs it needs are missing from the test file"


def option_values(arguments, *names):
    """Values of the last of ``names`` in ``arguments``, or ``None``.

    ``-c 2 3 -k`` gives ``['2', '3']`` for ``-c``: an option takes every token
    up to the next option, the way argparse reads ``nargs="+"``.
    """
    tokens = shlex.split(arguments or "")
    values = None
    for index, token in enumerate(tokens):
        if token not in names:
            continue
        values = []
        for value in tokens[index + 1:]:
            if value.startswith("-") and not value.lstrip("-").replace(".", "").isdigit():
                break
            values.append(value)
    return values


class TrainingMetrics(ModelTask):
    """Plot losses, accuracies and learning rate of the training."""

    metrics_args = luigi.Parameter(
        default="",
        description="additional arguments forwarded to plot_training_metrics.py",
    )

    def requires(self):
        return self.clone(Training)

    def output(self):
        return self.marker("training_metrics.json")

    def run(self):
        version_dir = self.version_dir()
        plot_dir = os.path.join(version_dir, "training_plots")
        if os.path.isdir(plot_dir) and os.listdir(plot_dir) and not self.force_overwrite:
            raise RuntimeError(
                "{} already exists and is not empty; pass --overwrite-plots "
                "to replace the plots in it".format(plot_dir)
            )

        command = "python3 {script} -d {dir}".format(
            script=self.cfg.training_metrics_script, dir=version_dir
        )
        label = naming.options_label(self.options_path)
        if label and not {"-l", "--labels"} & set(shlex.split(self.metrics_args or "")):
            command += " -l {}".format(shlex.quote(label))
        if self.metrics_args:
            command += " " + self.metrics_args

        self.run_command(command)
        self.write_marker(self.output(), version_dir=version_dir, plot_dir=plot_dir)


class PlotTask(ModelTask):
    """Common behaviour of the efficiency and ROC plot tasks."""

    exclude_index = True

    #: 'efficiency' or 'roc'
    kind = None

    #: whether the plot pairs the jets, and therefore needs the resonances
    needs_resonances = False

    #: whether the plot needs the model to classify something
    needs_classification = False

    plot_name = luigi.Parameter(
        description="name of the plot configuration, i.e. the subdirectory the "
        "plots are written to (see the [efficiency_plots] and [roc_plots] "
        "sections of law.cfg)",
    )
    plot_dir = luigi.Parameter(
        default="",
        description="parent directory of all plots of this model; default: "
        "derived from the options basename",
    )
    plot_args = luigi.Parameter(
        default="",
        description="additional arguments forwarded to the plotting script",
    )
    region = luigi.Parameter(
        default="",
        description="region the plot is made in, replacing the one of the "
        "configured arguments, e.g. 'vbf_no_kin_cuts', 'vbf_presel', '4b' or "
        "'inclusive' for no selection at all; the plots of a region of their "
        "own are kept apart from the configured ones; default: the region of "
        "the [efficiency_plots] / [roc_plots] entry",
    )

    def requires(self):
        return self.clone(RegisterModel)

    @property
    def plot_definitions(self):
        return (
            self.cfg.efficiency_plots if self.kind == "efficiency" else self.cfg.roc_plots
        )

    @property
    def script(self):
        return (
            self.cfg.efficiency_script if self.kind == "efficiency" else self.cfg.roc_script
        )

    @property
    def shared_plot_base(self):
        """A directory configured for the plots of every model, if any."""
        return (
            self.cfg.eff_plot_base if self.kind == "efficiency" else self.cfg.roc_plot_base
        )

    @property
    def plot_base(self):
        """Where the plots of this kind are written.

        The training directory, so that everything of a training is in one
        place; ``eff_plot_base`` / ``roc_plot_base`` of law.cfg send them to a
        directory shared by all models instead.
        """
        return self.shared_plot_base or os.path.join(
            self.run_dir, "{}_plots".format(self.kind)
        )

    @property
    def main_dir(self):
        """The level between the base and the plots of one configuration.

        Inside the training directory there is nothing to keep apart but the
        evaluations, since the model is the directory itself; a shared base
        needs the name of the model as it always did.
        """
        if self.plot_dir:
            return self.plot_dir
        if self.shared_plot_base:
            return naming.derive_plot_dir(self.model_key) + self.eval_suffix
        return self.eval_key

    @property
    def region_suffix(self):
        return "_{}".format(self.region) if self.region else ""

    @property
    def configured_arguments(self):
        """The configured arguments, with ``--region`` replacing the region.

        ``-r`` is what ``efficiency_studies.py`` and ``ROC_plots.py`` call the
        region, and it is part of the arguments of every plot; giving one on
        the command line drops the configured one instead of passing both.
        """
        configured = self.plot_definitions.get(self.plot_name) or ""
        if not self.region:
            return configured

        tokens, keep, skip = shlex.split(configured), [], False
        for token in tokens:
            if skip:
                skip = False
            elif token in ("-r", "--region"):
                skip = True
            else:
                keep.append(token)
        keep += ["-r", self.region]
        return " ".join(shlex.quote(token) for token in keep)

    @property
    def plot_arguments(self):
        """What the plot really runs with: the resonances decide the pairings.

        An efficiency the event file has no resonance for cannot be computed,
        so it is switched off -- ``--ignore-higgs`` is added, ``--vbf``
        dropped -- and the plot is made with the other one.
        """
        arguments = self.configured_arguments
        if not self.needs_resonances:
            return arguments

        adapted, _ = self.event_info.efficiency_arguments(arguments)
        arguments = arguments if adapted is None else adapted
        if self.data:
            # no true pairing in data: what is left are the Higgs masses
            tokens = set(shlex.split(arguments))
            for flag, long_flag in (("-d", "--data"), ("-hm", "--histo-mass")):
                if not {flag, long_flag} & tokens:
                    arguments += " " + flag
        return arguments

    @property
    def target_dir(self):
        return os.path.join(
            self.plot_base, self.main_dir, self.plot_name + self.region_suffix
        )

    def output(self):
        return self.eval_marker("{}_{}.json".format(self.kind, self.plot_name))

    def recorded_skip(self):
        """Why the plot was not made when it ran, from its marker."""
        target = self.output()
        if not os.path.exists(target.path):
            return None
        try:
            with open(target.path) as fobj:
                return json.load(fobj).get("skipped")
        except (ValueError, OSError):
            return None

    def unsupported_reason(self):
        """Why the event file of the model does not allow this plot."""
        if self.data:
            if self.kind == "roc":
                return "the data have no true class to compute a ROC curve of"
            tokens = shlex.split(self.configured_arguments)
            if {"-ih", "--ignore-higgs"} & set(tokens):
                return (
                    "on data only the Higgs mass histograms are made, and this "
                    "plot leaves the Higgs pairing out"
                )
        if self.needs_classification:
            missing = self.event_info.classification_missing()
            if missing:
                return missing
        if not self.needs_resonances:
            return None
        # a model trained with no assignment loss has resonances in its event
        # file but never learnt the pairing: its predicted indices are noise
        # (SPANet's default scale is 1)
        options = naming.load_options(self.options_path)
        if float(options.get("assignment_loss_scale", 1.0)) == 0:
            return "{} trains with assignment_loss_scale 0, so the model does not pair the jets".format(
                os.path.basename(self.options_path)
            )
        return self.event_info.unsupported(self.configured_arguments)

    @property
    def full_arguments(self):
        """Everything the script is given, ``--plot-args`` included."""
        return " ".join(a for a in (self.plot_arguments, self.plot_args) if a)

    def missing_data(self, registration):
        """Why the files of this model hold nothing to plot, or ``None``.

        Checked when the plot runs, since the prediction exists only then:

        * the classes of ``-c`` (efficiency plots): a test file without any
          event of them -- class 1 for the VBF efficiencies, 2 and 3 for
          ZZ/ZH -- has no efficiency to show;
        * the inputs the region reads, e.g. ``INPUTS/HiggsLeading/mass`` and
          ``INPUTS/HiggsSubLeading/mass`` for the ``signal_region`` ones, in
          the test file and in the prediction.
        """
        test_file = registration["test_file"]
        prediction = registration["prediction_file"]
        arguments = self.full_arguments

        classes = option_values(arguments, "-c", "--class-label")
        if self.kind == "efficiency" and classes and os.path.exists(test_file):
            present = eventinfo.file_classes(test_file)
            if present is not None and not {int(c) for c in classes} & present:
                return "{} holds no event of class {}".format(
                    os.path.basename(test_file), " or ".join(classes)
                )

        region = (option_values(arguments, "-r", "--region") or ["inclusive"])[-1]
        needed = eventinfo.region_inputs(region)
        for path in (test_file, prediction):
            if not needed or not os.path.exists(path):
                continue
            missing = eventinfo.missing_inputs(path, needed)
            if missing:
                return "{} has no {}, which the region '{}' needs".format(
                    os.path.basename(path), " or ".join(missing), region
                )
        return None

    def skip(self, reason, configuration, arguments):
        """Record that the plot was not made, and why."""
        self.publish_message("{} was not made: {}".format(self.plot_name, reason))
        self.write_marker(
            self.output(),
            skipped=reason,
            configuration=configuration,
            arguments=arguments,
        )

    def check_target_dir(self):
        """Refuse to silently write into a directory that already holds plots."""
        if self.force_overwrite or not os.path.isdir(self.target_dir):
            return
        if not os.listdir(self.target_dir):
            return
        if self.marker_is_stale(self.output()):
            # the plots in there are the ones this very task made for an
            # earlier training, and they are what makes it rerun now
            self.publish_message(
                "replacing the plots of an earlier training in {}".format(
                    self.target_dir
                )
            )
            return
        raise RuntimeError(
            "{} already exists and is not empty; pass --overwrite-plots to write "
            "into it anyway, or choose another parent directory with "
            "--plot-dir".format(
                self.target_dir
            )
        )

    def run(self):
        if self.plot_name not in self.plot_definitions:
            raise ValueError(
                "unknown {} plot '{}', known ones: {}".format(
                    self.kind, self.plot_name, ", ".join(sorted(self.plot_definitions))
                )
            )

        reason = self.unsupported_reason()
        if reason:
            raise RuntimeError(
                "the {} plot '{}' cannot be made for this model: {}; it is "
                "left out of hh4b.{}Plots".format(
                    self.kind,
                    self.plot_name,
                    reason,
                    "Efficiency" if self.kind == "efficiency" else "Roc",
                )
            )

        configuration = self.input()[self.kind].path
        arguments = self.plot_arguments

        with open(self.input()["summary"].path) as fobj:
            registration = json.load(fobj)
        reason = self.missing_data(registration)
        if reason:
            self.skip(reason, configuration, arguments)
            return

        self.check_target_dir()
        os.makedirs(os.path.join(self.plot_base, self.main_dir), exist_ok=True)

        if arguments != self.configured_arguments:
            self.publish_message(
                "the resonances of {} give: {}".format(
                    os.path.basename(self.event_info.path), arguments
                )
            )
        command = "cd {base} && python3 {script} -pd {pd} -conf {conf} {args}".format(
            base=self.plot_base,
            script=self.script,
            pd=os.path.join(self.main_dir, self.plot_name + self.region_suffix),
            conf=configuration,
            args=arguments,
        )
        if self.plot_args:
            command += " " + self.plot_args

        code = self.run_command(command, tolerate=MISSING_SAMPLES)
        if code != 0:
            # the samples (or the inputs of the region) this plot asks for are
            # not in the files of any model, which is what most trainings look
            # like: the plot is not made, and that is the end of it
            self.publish_message("its output is in {}".format(self.last_command_log))
            self.skip(MISSING_SAMPLES_REASON, configuration, arguments)
            return

        self.write_marker(
            self.output(),
            plot_dir=self.target_dir,
            configuration=configuration,
            arguments=arguments,
        )


class EfficiencyPlot(PlotTask):
    """One efficiency configuration, e.g. ``VBFEff_vbf_no_kin_cuts``."""

    kind = "efficiency"
    needs_resonances = True


class RocPlot(PlotTask):
    """One ROC configuration, e.g. ``vbf_no_kin_cuts``."""

    kind = "roc"
    needs_classification = True


class PlotCollection(ModelTask, law.WrapperTask):
    """All plot configurations of one kind."""

    exclude_index = True

    plot_task = None
    plot_dir = luigi.Parameter(
        default="",
        description="parent directory of all plots of this model; default: "
        "derived from the options basename",
    )
    region = luigi.Parameter(
        default="",
        description="region every plot is made in, replacing the configured "
        "ones, e.g. 'inclusive' for no selection at all; default: the region "
        "of each entry",
    )

    @property
    def definitions(self):
        return (
            self.cfg.efficiency_plots
            if self.plot_task is EfficiencyPlot
            else self.cfg.roc_plots
        )

    def skipped(self):
        """``{plot: reason}`` of the plots the event file does not allow."""
        skipped = {}
        for name in sorted(self.definitions):
            reason = self.clone(self.plot_task, plot_name=name).unsupported_reason()
            if reason:
                skipped[name] = reason
        return skipped

    def requires(self):
        skipped = self.skipped()
        return [
            self.clone(self.plot_task, plot_name=name)
            for name in sorted(self.definitions)
            if name not in skipped
        ]


class EfficiencyPlots(PlotCollection):
    """Every efficiency plot defined in the ``[efficiency_plots]`` section."""

    plot_task = EfficiencyPlot


class RocPlots(PlotCollection):
    """Every ROC plot defined in the ``[roc_plots]`` section."""

    plot_task = RocPlot
