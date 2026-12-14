"""Derivation of every name used by the pipeline from the options file.

The rules implemented here are the ones that were previously applied by hand:
the test file follows from the training file, the ``true_dict`` key, the plot
label and the plot directory follow from the options file basename.
"""

import json
import os
import re

from law_tasks.config import settings


def load_options(options_file):
    """Load a SPANet options JSON file and return its content."""
    with open(options_file) as fobj:
        return json.load(fobj)


def model_key(options_file, suffix=""):
    """``hh4b_pairing_..._ClassLoss7`` from ``.../hh4b_pairing_..._ClassLoss7.json``."""
    return os.path.splitext(os.path.basename(options_file))[0] + (suffix or "")


#: optional key of the options file holding the legend label of the model
LABEL_KEY = "plot_label"


def options_label(options_file):
    """The ``plot_label`` entry of the options file, or ``None``.

    When present it is the legend label of the model in every plot
    (efficiencies, ROC curves, training metrics) instead of the one derived
    from the options basename by :func:`derive_label`.
    """
    label = load_options(options_file).get(LABEL_KEY)
    if label is None:
        return None
    label = str(label).strip()
    return label or None


def training_file(options_file):
    """The ``training_file`` entry of the options file, with variables expanded."""
    options = load_options(options_file)
    path = options.get("training_file")
    if not path:
        raise ValueError("no 'training_file' entry in {}".format(options_file))
    return os.path.expandvars(path)


def event_info_file(options_file):
    """The ``event_info_file`` entry of the options file, with variables expanded."""
    options = load_options(options_file)
    path = options.get("event_info_file")
    if not path:
        raise ValueError("no 'event_info_file' entry in {}".format(options_file))
    return os.path.expandvars(os.path.expanduser(path))


def derive_test_file(train_file):
    """Map a training file onto the file the model has to be evaluated on.

    ``_train.h5`` becomes ``_test.h5`` and every ``PtFlatten`` is dropped from
    the *basename*: a model trained on a pt flattened sample has to be
    evaluated on the non flattened one.
    """
    directory, basename = os.path.split(train_file)

    if not basename.endswith("_train.h5"):
        raise ValueError(
            "training file '{}' does not end with '_train.h5', pass the test "
            "file explicitly with --test-file".format(train_file)
        )
    basename = basename[: -len("_train.h5")] + "_test.h5"
    basename = basename.replace("PtFlatten", "")

    if "PtFlatten" in basename:  # defensive, replace() above removes all of them
        raise ValueError("could not remove 'PtFlatten' from '{}'".format(basename))

    return os.path.join(directory, basename)


def prediction_name(test_file, eval_tag=""):
    """Name of the prediction file written by ``spanet.predict``.

    The evaluation tag is part of the name, so evaluating a model on two files
    that share a basename but live in different directories cannot produce the
    same prediction twice.
    """
    prefix = "predict_{}_".format(eval_tag) if eval_tag else "predict_"
    return prefix + os.path.basename(test_file)


def _strip_model_prefix(key):
    prefix = settings().model_prefix
    return key[len(prefix):] if prefix and key.startswith(prefix) else key


def _drop_training_only_tokens(tokens):
    patterns = [re.compile(r"\A(?:{})\Z".format(p)) for p in settings().training_only_tokens]
    return [t for t in tokens if not any(p.match(t) for p in patterns)]


def derive_true_key(key):
    """``true_dict`` key of the dataset a model is evaluated on.

    Tokens that only describe the training (the loss scale, the number of
    epochs, the pt flattening) are dropped, so that models differing only by
    those share the same truth entry.
    """
    stripped = _strip_model_prefix(key)
    tokens = _drop_training_only_tokens(stripped.split("_"))
    return settings().true_key_prefix + "_".join(tokens)


def derive_label(key):
    """Human readable legend entry, e.g. ``VBF pair+clas - JetTotal - DNN Vars``."""
    cfg = settings()

    stripped = _strip_model_prefix(key)
    has_prefix = bool(cfg.label_strip) and stripped.startswith(cfg.label_strip)
    if has_prefix:
        stripped = stripped[len(cfg.label_strip):]

    tokens = []
    for token in stripped.split("_"):
        if not token:
            continue
        token = cfg.label_replacements.get(token, token)
        if token in cfg.label_train_tokens:
            token += " Train"
        tokens.append(token)

    if has_prefix and cfg.label_prefix:
        tokens.insert(0, cfg.label_prefix)

    return " - ".join(tokens)


def derive_plot_dir(key):
    """Parent directory of all plots of one model, e.g. ``plots_VBFPairing_...``."""
    return "plots_" + _strip_model_prefix(key)


def derive_eval_tag(test_file, default_test_file, max_length=50):
    """Short name of an evaluation on a file other than the model's own one.

    The tokens that the two file names do not share identify the sample, e.g.
    ``..._vbfPreselJetTotalSPANetPadded_test.h5`` evaluated by a model whose
    own test file is ``..._vbfNoKinCutJetTotalSPANetPadded_test.h5`` gives
    ``vbfPreselJetTotalSPANetPadded``.  When the two names are identical the
    directory holding the file is used instead.
    """
    stem = os.path.basename(test_file)
    for suffix in ("_test.h5", ".h5"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break

    default_stem = os.path.basename(default_test_file or "")
    known = set(default_stem.split("_"))
    tokens = [t for t in stem.split("_") if t and t not in known]

    if not tokens:
        directory = os.path.basename(os.path.dirname(os.path.abspath(test_file)))
        tokens = [re.sub(r"\A(out_|out_spanet_input_)", "", directory)]

    tag = re.sub(r"[^A-Za-z0-9_.-]+", "", "_".join(tokens)).strip("_")
    return tag[:max_length].strip("_") or "eval"


def pick_color(used_colors, palette=None):
    """First color of the palette that is not used by another model yet."""
    palette = palette or settings().palette
    used = set(used_colors)
    for color in palette:
        if color not in used:
            return color
    # more models than colors: cycle, keeping the assignment deterministic
    return palette[len(used) % len(palette)]


def extra_entries(key):
    """Additional ``spanet_dict``/``true_dict`` items implied by the model name.

    Configured in the ``[model_extras]`` section of ``law.cfg``.
    """
    spanet_extra, true_extra = {}, {}
    for token, extras in settings().model_extras.items():
        if token in key:
            spanet_extra.update(extras.get("spanet", {}))
            true_extra.update(extras.get("true", {}))
    return spanet_extra, true_extra
