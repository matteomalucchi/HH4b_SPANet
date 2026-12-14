"""Resolution of all site/user specific settings used by the law tasks.

Every setting is looked up in this order:

1. the ``law.cfg`` file (section ``[hh4b_spanet]``),
2. an environment variable,
3. a generic default derived from ``$USER`` / the repository location.

Nothing here is hard coded to a specific user, so the same ``law.cfg`` works
for everybody.
"""

import json
import os
import string
from functools import lru_cache

try:  # law is only needed when running the tasks, not for the unit tests
    import law

    _law_config = law.config.Config.instance()
except ImportError:  # pragma: no cover
    _law_config = None


#: repository root (the directory containing ``law_tasks``)
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: main section of ``law.cfg`` holding the paths
SECTION = "hh4b_spanet"

DEFAULT_APPTAINER_IMAGE = (
    "/cvmfs/unpacked.cern.ch/registry.hub.docker.com/cmsml/cmsml:latest"
)

#: colors used for new entries, in the order in which they are assigned
DEFAULT_PALETTE = [
    "orange",
    "blue",
    "green",
    "red",
    "purple",
    "magenta",
    "dodgerblue",
    "firebrick",
    "teal",
    "darkorange",
    "lime",
    "cyan",
    "brown",
    "gold",
    "navy",
    "black",
]

#: efficiency plots produced by ``hh4b.EfficiencyPlots``: name -> extra arguments
DEFAULT_EFFICIENCY_PLOTS = {
    "VBFEff_vbf_no_kin_cuts": "--vbf -c 1 -ih -r vbf_no_kin_cuts -k",
    "VBFEff_vbf_presel": "--vbf -c 1 -ih -r vbf_presel -k",
    "HiggsEff_ggF_inclusive": "-c 0 -r inclusive -k --histo-mass",
    # the Higgs pairing on the VBF events; -vl: their 'kl' is really C2V
    "HiggsEff_VBF_inclusive": "-c 1 -r inclusive -vl -k --histo-mass",
    # ZZ (class 2) and ZH (class 3) apart; only a few test files hold them
    "HiggsEff_ZZ_inclusive": "-c 2 -r inclusive -k --histo-mass",
    "HiggsEff_ZH_inclusive": "-c 3 -r inclusive -k --histo-mass",
}

#: ROC plots produced by ``hh4b.RocPlots``: name -> extra arguments
DEFAULT_ROC_PLOTS = {
    # no selection at all: what every classifying model can be plotted in
    "inclusive": "-r inclusive -klb 1 all -s 0.8",
    "vbf_no_kin_cuts": "-r vbf_no_kin_cuts -klb 1 all -s 0.8",
    "vbf_presel": "-r vbf_presel -klb 1 all -s 0.8",
    # the same, inside the RHH signal region of the two Higgs masses
    "signal_region_vbf_no_kin_cuts": "-r signal_region_vbf_no_kin_cuts -klb 1 all -s 0.8",
    "signal_region_vbf_presel": "-r signal_region_vbf_presel -klb 1 all -s 0.8",
}

#: additional dictionary entries triggered by a token of the options basename
DEFAULT_MODEL_EXTRAS = {
    "JetVBFHiggs": {
        "spanet": {"jet_coll": "JetVBF", "n_higgs_jets": 0, "offset_jet_idx": -4},
        "true": {"jet_coll_higgs": "JetVBF", "n_higgs_jets": 0},
    },
}


def cfg_get(option, env_var=None, default=None):
    """Return ``option`` from ``law.cfg``, then from ``env_var``, then ``default``."""
    if _law_config is not None and _law_config.has_option(SECTION, option):
        value = _law_config.get_expanded(SECTION, option)
        if value not in (None, "", "None"):
            return os.path.expandvars(os.path.expanduser(str(value)))

    if env_var and os.environ.get(env_var):
        return os.path.expandvars(os.path.expanduser(os.environ[env_var]))

    return default


def cfg_section(section, default=None):
    """Return a whole ``law.cfg`` section as a dict, or ``default`` if absent."""
    if _law_config is not None and _law_config.has_section(section):
        items = dict(_law_config.items(section))
        if items:
            return items
    return dict(default or {})


def _user():
    return os.environ.get("USER") or os.environ.get("LOGNAME") or ""


def _default_eos_base():
    """``<eos home>/spanet_infos`` when on lxplus, ``$HOME/spanet_infos`` otherwise."""
    if os.environ.get("SPANET_OUT_DIR"):
        return os.path.dirname(os.path.expandvars(os.environ["SPANET_OUT_DIR"]).rstrip("/"))

    user = _user()
    if user:
        eos_home = "/eos/user/{}/{}".format(user[0], user)
        if os.path.isdir(eos_home):
            return os.path.join(eos_home, "spanet_infos")

    return os.path.join(os.path.expanduser("~"), "spanet_infos")


class Settings(object):
    """Lazily resolved collection of all configurable values."""

    # -- directories ------------------------------------------------------

    @property
    def repo_dir(self):
        return cfg_get("repo_dir", "HH4B_SPANET_DIR", REPO_DIR)

    @property
    def spanet_main_dir(self):
        """Directory holding both the ``SPANet`` and ``HH4b_SPANet`` checkouts."""
        return cfg_get(
            "spanet_main_dir",
            "SPANET_MAIN_DIR",
            os.path.dirname(self.repo_dir),
        )

    @property
    def spanet_env_dir(self):
        """The python virtual environment (e.g. ``spanet_env_test_eos``)."""
        return cfg_get(
            "spanet_env_dir",
            "SPANET_ENV_DIR",
            os.environ.get("VIRTUAL_ENV", ""),
        )

    @property
    def eos_base(self):
        return cfg_get("eos_base", "SPANET_EOS_BASE", _default_eos_base())

    @property
    def web_base(self):
        """The published area the trainings are written into.

        ``php-plots`` is served by the CERN website, so everything a training
        produces -- the plots included -- can be looked at in a browser.
        """
        user = _user()
        if user:
            eos_home = "/eos/user/{}/{}".format(user[0], user)
            if os.path.isdir(eos_home):
                default = os.path.join(eos_home, "php-plots", "SPANet_studies")
                return cfg_get("web_base", "SPANET_WEB_BASE", default)
        return cfg_get(
            "web_base",
            "SPANET_WEB_BASE",
            os.path.join(self.eos_base, "php-plots", "SPANet_studies"),
        )

    @property
    def output_base(self):
        """Directory holding the training directories.

        One directory per model and seed lives in here, and everything that
        belongs to that training is inside it: the checkpoints, the
        prediction, the generated configurations, the journal and the plots.
        """
        return cfg_get(
            "output_base",
            "SPANET_OUT_DIR",
            os.path.join(self.web_base, "training_outputs"),
        )

    @property
    def eff_plot_base(self):
        """Shared directory for the efficiency plots; empty: the training one."""
        return cfg_get("eff_plot_base", "SPANET_EFF_PLOT_DIR", "")

    @property
    def roc_plot_base(self):
        """Shared directory for the ROC plots; empty: the training one."""
        return cfg_get("roc_plot_base", "SPANET_ROC_PLOT_DIR", "")

    @property
    def work_dir(self):
        """Fallback journal directory of the tasks that have no training.

        The configurations, the plots and the journal of a model live in its
        training directory; this is only what is left for a task that belongs
        to no training at all.
        """
        return cfg_get(
            "work_dir",
            "SPANET_LAW_WORK_DIR",
            os.path.join(self.eos_base, "law_work"),
        )

    def expand(self, path):
        """Expand ``~`` and the variables of a path written in an options file.

        A variable that is not exported falls back to the setting of the same
        meaning, so that a law.cfg alone is enough.
        """
        expanded = os.path.expandvars(os.path.expanduser(str(path)))
        if "$" in expanded:
            expanded = string.Template(expanded).safe_substitute(
                SPANET_MAIN_DIR=self.spanet_main_dir,
                SPANET_ENV_DIR=self.spanet_env_dir,
                SPANET_OUT_DIR=self.output_base,
            )
        return expanded

    # -- scripts and base configurations ----------------------------------

    @property
    def efficiency_script(self):
        return cfg_get(
            "efficiency_script",
            None,
            os.path.join(self.repo_dir, "utils", "performance", "efficiency_studies.py"),
        )

    @property
    def roc_script(self):
        return cfg_get(
            "roc_script",
            None,
            os.path.join(self.repo_dir, "utils", "roccurves", "ROC_plots.py"),
        )

    @property
    def training_metrics_script(self):
        return cfg_get(
            "training_metrics_script",
            None,
            os.path.join(self.repo_dir, "scripts", "plot_training_metrics.py"),
        )

    def _base_config(self, option, env_var, kind, example, default=None):
        """A configuration the generated one extends, as an absolute path.

        A relative path is read from the repository, so that the setting can
        name a configuration tracked in git without a full path.
        """
        path = cfg_get(option, env_var, default)
        if not path:
            raise RuntimeError(
                "no configuration for the {} plots: export ${} (or set "
                "'{}' in the [hh4b_spanet] section of law.cfg) to the "
                "configuration the generated one has to extend, e.g.\n"
                "  export {}={}".format(kind, env_var, option, env_var, example)
            )

        path = os.path.expandvars(os.path.expanduser(path))
        if not os.path.isabs(path):
            path = os.path.join(self.repo_dir, path)
        if not os.path.exists(path):
            raise RuntimeError(
                "the {} configuration '{}' does not exist (from '{}' / "
                "${})".format(kind, path, option, env_var)
            )
        return os.path.abspath(path)

    @property
    def eff_base_config(self):
        """The efficiency configuration the generated one extends.

        There is no default: which models a new one is drawn next to is a
        choice, and guessing it silently compares against something else than
        intended.  It has to be named, in law.cfg or in the environment.
        """
        return self._base_config(
            "eff_base_config",
            "SPANET_EFF_BASE_CONFIG",
            "efficiency",
            os.path.join(
                self.repo_dir,
                "utils",
                "performance",
                "efficiency_configuration_vbf_ggf.py",
            ),
        )

    @property
    def roc_base_config(self):
        """The ROC configuration the generated one extends.

        Like the efficiency one there is no default: which models a new one is
        drawn next to is a choice.  It has to be named, in law.cfg or in the
        environment.
        """
        return self._base_config(
            "roc_base_config",
            "SPANET_ROC_BASE_CONFIG",
            "ROC",
            os.path.join(
                self.repo_dir,
                "utils",
                "roccurves",
                "roc_configuration_vbf_ggf.py",
            ),
        )

    # -- dataset conversion and transfer -----------------------------------

    @property
    def coffea_base(self):
        """Directory holding the coffea outputs on the conversion machine."""
        return cfg_get("coffea_base", "SPANET_COFFEA_BASE", os.getcwd())

    @property
    def input_base(self):
        """Local directory holding the SPANet h5 inputs."""
        return cfg_get(
            "input_base",
            "SPANET_INPUT_DIR",
            os.path.join(self.eos_base, "spanet_inputs"),
        )

    @property
    def remote_host(self):
        """``user@host`` the converted files are copied to; empty means local."""
        user = _user()
        default = "{}@lxplus.cern.ch".format(user) if user else ""
        return cfg_get("remote_host", "SPANET_REMOTE_HOST", default)

    @property
    def remote_input_base(self):
        """Directory on :py:attr:`remote_host` holding the SPANet h5 inputs."""
        host = self.remote_host
        user = host.split("@")[0] if "@" in host else _user()
        default = self.input_base
        if user:
            default = "/eos/user/{}/{}/spanet_infos/spanet_inputs".format(user[0], user)
        return cfg_get("remote_input_base", "SPANET_REMOTE_INPUT_DIR", default)

    @property
    def rsync_options(self):
        return cfg_get("rsync_options", "SPANET_RSYNC_OPTIONS", "-avh --partial")

    # -- onnx export -------------------------------------------------------

    @property
    def onnx_base(self):
        """Shared directory for the exported models; empty: the training one.

        The ONNX file belongs to the training it was exported from, so it is
        written next to it; set this to collect the models of every training
        in one directory instead.
        """
        return cfg_get("onnx_base", "SPANET_ONNX_DIR", "")

    @property
    def onnx_host(self):
        """``user@host`` the ONNX model is copied to; empty or 'local': no ssh."""
        return cfg_get("onnx_host", "SPANET_ONNX_HOST", "")

    @property
    def onnx_remote_dir(self):
        """Directory on :py:attr:`onnx_host` the ONNX model is copied into.

        Empty means the model is exported and not copied anywhere: not
        everybody reads the models from another machine.
        """
        return cfg_get("onnx_remote_dir", "SPANET_ONNX_REMOTE_DIR", "")

    @property
    def converter_script(self):
        return cfg_get(
            "converter_script",
            None,
            os.path.join(
                self.repo_dir, "utils", "dataset", "coffea_to_h5_direct.py"
            ),
        )

    @property
    def collections_module(self):
        """Module defining the named jet/global collection groups."""
        return cfg_get(
            "collections_module",
            None,
            os.path.join(
                self.repo_dir, "utils", "dataset", "collections_coffea_to_h5_direct.py"
            ),
        )

    @property
    def conversion_env(self):
        """Virtual environment sourced for the conversion; empty: current one."""
        return cfg_get("conversion_env", "SPANET_CONVERSION_ENV", "")

    @property
    def pnfs_door(self):
        """xrootd door the h5 files are copied to /pnfs through."""
        return cfg_get(
            "pnfs_door", "SPANET_PNFS_DOOR", "root://t3dcachedb03.psi.ch:1094/"
        )

    @property
    def conversion_python(self):
        return cfg_get("conversion_python", "SPANET_CONVERSION_PYTHON", "python3")

    @property
    def dataset_config(self):
        """YAML file describing the datasets that can be converted."""
        return cfg_get(
            "dataset_config",
            "SPANET_DATASET_CONFIG",
            os.path.join(REPO_DIR, "law_tasks", "datasets.yaml"),
        )

    # -- apptainer --------------------------------------------------------

    @property
    def apptainer_image(self):
        return cfg_get(
            "apptainer_image", "SPANET_APPTAINER_IMAGE", DEFAULT_APPTAINER_IMAGE
        )

    @property
    def extra_binds(self):
        """Bind mounts added to the ones that are there anyway.

        The shared EOS areas of the group belong here: they are the same for
        everybody, so they are tracked in law.cfg, and the containers of the
        tasks *and* of the training jobs are given them.
        """
        sources = [
            cfg_get("extra_binds", default=""),
            os.environ.get("SPANET_APPTAINER_EXTRA_BINDS", ""),
        ]
        # both are *additions*, so the environment adds to the file instead of
        # replacing it
        return [
            os.path.expandvars(os.path.expanduser(bind.strip()))
            for raw in sources
            for bind in raw.replace("\n", ",").split(",")
            if bind.strip()
        ]

    @property
    def apptainer_binds(self):
        """Bind mounts of the apptainer container, as a list of paths."""
        raw = cfg_get("apptainer_binds", "SPANET_APPTAINER_BINDS", None)
        if raw:
            binds = [b.strip() for b in raw.replace("\n", ",").split(",")]
        else:
            binds = list(self.default_binds())
        binds += self.extra_binds

        # keep the order, drop duplicates, paths inside another bind and
        # paths that do not exist (apptainer refuses to bind those)
        result = []
        for bind in binds:
            bind = os.path.expandvars(bind).rstrip("/")
            if not bind or not os.path.exists(bind):
                continue
            if any(bind == b or bind.startswith(b + os.sep) for b in result):
                continue
            result.append(bind)
        return result

    def default_binds(self):
        binds = ["/afs", "/cvmfs", "/etc/sysconfig/ngbauth-submit"]

        user = _user()
        if user:
            binds.append("/eos/user/{}/{}".format(user[0], user))

        # make sure the directories the tasks read from/write to are visible
        for path in (
            self.eos_base,
            self.web_base,
            self.output_base,
            self.onnx_base,
            self.eff_plot_base,
            self.roc_plot_base,
            self.work_dir,
            self.spanet_main_dir,
            self.spanet_env_dir,
        ):
            if path:
                binds.append(_mount_root(path))

        if os.environ.get("XDG_RUNTIME_DIR"):
            binds.append(os.environ["XDG_RUNTIME_DIR"])

        return binds

    # -- naming conventions ------------------------------------------------

    @property
    def model_prefix(self):
        """Prefix of the options basename that is stripped for derived names."""
        return cfg_get(
            "model_prefix", None, "hh4b_pairing_vbf_ggf_all_Klambda_"
        )

    @property
    def true_key_prefix(self):
        """Replacement of :py:attr:`model_prefix` in the ``true_dict`` keys."""
        return cfg_get("true_key_prefix", None, "9jets_all_Klambda_")

    @property
    def label_prefix(self):
        """Label given to the token that is stripped by :py:attr:`label_strip`."""
        return cfg_get("label_prefix", None, "VBF pair+clas")

    @property
    def label_strip(self):
        return cfg_get("label_strip", None, "VBFPairing_")

    @property
    def training_only_tokens(self):
        """Tokens that describe the training only and not the input dataset."""
        raw = cfg_get("training_only_tokens", None, r"ClassLoss\d*, PtFlatten, \d+e")
        return [t.strip() for t in raw.split(",") if t.strip()]

    @property
    def label_replacements(self):
        raw = cfg_get("label_replacements", None, '{"DNNVars": "DNN Vars"}')
        return json.loads(raw)

    @property
    def label_train_tokens(self):
        """Tokens that get a trailing ``Train`` in the label."""
        raw = cfg_get("label_train_tokens", None, "VBFNoKinCut, VBFPresel")
        return [t.strip() for t in raw.split(",") if t.strip()]

    @property
    def palette(self):
        raw = cfg_get("palette", None, None)
        if raw:
            return [c.strip() for c in raw.replace("\n", ",").split(",") if c.strip()]
        return list(DEFAULT_PALETTE)

    @property
    def klambda(self):
        return cfg_get("klambda", None, "postEE")

    # -- plot definitions --------------------------------------------------

    @property
    def efficiency_plots(self):
        return cfg_section("efficiency_plots", DEFAULT_EFFICIENCY_PLOTS)

    @property
    def roc_plots(self):
        return cfg_section("roc_plots", DEFAULT_ROC_PLOTS)

    @property
    def model_extras(self):
        """``token -> {"spanet": {...}, "true": {...}}`` additions."""
        section = cfg_section("model_extras", None)
        if not section:
            return {key: dict(value) for key, value in DEFAULT_MODEL_EXTRAS.items()}

        extras = {}
        for key, value in section.items():
            token, _, kind = key.rpartition(".")
            if not token or kind not in ("spanet", "true"):
                raise ValueError(
                    "invalid [model_extras] key '{}', expected '<token>.spanet' "
                    "or '<token>.true'".format(key)
                )
            extras.setdefault(token, {})[kind] = json.loads(value)
        return extras


@lru_cache(maxsize=1)
def settings():
    """Return the (cached) :py:class:`Settings` singleton."""
    return Settings()


def _mount_root(path):
    """Return the mount point that has to be bound to make ``path`` visible.

    ``/eos/user/x/xyz/foo/bar`` -> ``/eos/user/x/xyz``, ``/afs/...`` -> ``/afs``.
    Everything else is bound as it is.
    """
    path = os.path.expandvars(path)
    parts = [p for p in path.split(os.sep) if p]
    if not parts:
        return path
    if parts[0] == "afs":
        return "/afs"
    if parts[0] == "eos" and len(parts) >= 4 and parts[1] == "user":
        return os.sep + os.sep.join(parts[:4])
    return path
