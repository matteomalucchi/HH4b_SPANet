#!/usr/bin/env python3

import re
import os
import argparse
import awkward as ak
import coffea.util
import h5py
import numpy as np
import json
import pyarrow
import pyarrow.dataset as ds
import pathlib
from collections import defaultdict

from collections_coffea_to_h5_direct import (
    KEEP_TOGETHER_COLLECTIONS,
    jet_collections_dict,
    global_collections_dict,
    jet_like_global_collections_dict,
    global_regroup_dict,
)
from weights_handling_coffea_to_h5_direct import (
    compute_weight_norm_map,
    process_weights,
)
from downsampling_coffea_to_h5_direct import (
    parse_downsample,
    compute_downsample_masks,
)

COFFEA_PADDING_VALUE = -999.0
H5_PADDING_VALUE = 9999.0
SEED = 9999
_permutations = {}
_pt_flatten_mixing_warned = False
# number of events written per jet collection group and dataset: {group: {dataset: [n_train, n_test]}}
_event_counts = defaultdict(lambda: defaultdict(lambda: [0, 0]))

OLD_RESONANCES = {
    "h1": (1, ("b1", "b2")),
    "h2": (2, ("b3", "b4")),
    "vbf": (3, ("q1", "q2")),
}
DEFAULT_RESONANCES = {
    "h1": (1, ("b1", "b2")),
    "h2": (2, ("b1", "b2")),
    "vbf": (3, ("q1", "q2")),
}
# the daughters of h2 are the names of the TARGETS written into the h5, so the
# set chosen here has to be the one of the EVENT section of the event file the
# model is trained with: 'h2: b3, b4' is OLD_RESONANCES, 'h2: b1, b2' is
# DEFAULT_RESONANCES
RESONANCES_DICT = {
    "DEFAULT_RESONANCES": DEFAULT_RESONANCES,
    "OLD_RESONANCES": OLD_RESONANCES,
}
# added to whichever set is chosen
EXTRA_RESONANCES = {"add": (-1, ("a1",))}
RESONANCES = dict(DEFAULT_RESONANCES, **EXTRA_RESONANCES)
MIN_NUM_JETS = 4
# Columns that only exist for MC (pt-flattening weights and pt-flattened
# collections). They are not saved in data, so when the file holds data
# datasets they are dropped for every dataset (to keep the h5 consistent) and
# the jet collection groups made of pt-flattened collections are skipped
MC_ONLY_COLUMN_PATTERNS = ["PtFlatten", "random_pt_weights"]
# Columns that only exist for data: not saved as inputs when there is MC as well
DATA_ONLY_COLUMN_PATTERNS = ["morphing_weight"]
# Attribute of the h5 file holding the class labels: the label at position i
# is the process of class i in CLASSIFICATIONS/EVENT/class
CLASS_LABELS_ATTR = "class_labels"

# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------


p = argparse.ArgumentParser(
    "coffea → HDF5 converter",
    formatter_class=argparse.ArgumentDefaultsHelpFormatter,
)

p.add_argument("-i", "--input", required=True, help="Input coffea file path")
p.add_argument(
    "-o",
    "--output",
    required=True,
    help="Output HDF5 file path prefix (e.g. path/to/file/prefix_name)",
)
p.add_argument(
    "-r",
    "--regions",
    nargs="+",
    default=["2b_signal_region_postW", "4b_signal_region"],
    help="Regions to use for each class label",
)
p.add_argument(
    "-cl",
    "--class-labels",
    nargs="*",
    default=["DATA", "GluGlu"],
    help="Class labels to use for classification. A dataset belongs to the first class "
    "label contained in its name (case-insensitive); a label with '*' is a pattern, "
    "'*' standing for any characters, e.g. 'GluGlu*2024' for the 2024 GluGlu datasets "
    "only. When reading from parquet, only the "
    "datasets matching one of the class labels are loaded. If passed with no values "
    "(`-cl`), all the datasets are saved without the CLASSIFICATIONS group and exactly "
    "one region has to be given with --regions.",
)
p.add_argument(
    "-rd",
    "--resonance-list",
    nargs="+",
    default=["h1", "h2", "vbf", "add"],
    help="Resonances to be produced either for dummies or from provenance",
)
p.add_argument(
    "-rs",
    "--resonances",
    choices=sorted(RESONANCES_DICT),
    default="DEFAULT_RESONANCES",
    help="Set of resonances the TARGETS are written with, i.e. the names of "
    "the daughters of each resonance: 'h2: b1, b2' for DEFAULT_RESONANCES, "
    "'h2: b3, b4' for OLD_RESONANCES. It has to match the EVENT section of "
    "the event file the model is trained with.",
)
p.add_argument(
    "-j",
    "--jets",
    nargs="+",
    default=["JetTotalSPANetPtFlattenPadded", "JetTotalSPANetPadded"],
    help="Jet collections to process (must match keys in coffea file)."
    + "\nIf the value is one of the predefined uppercase collection groups (e.g. 'JET_COLLECTIONS_SEPARATE_HIGGS_VBF'), it will be replaced by the corresponding list of collections defined in collections_coffea_to_h5_direct.py.",
)
p.add_argument(
    "-g",
    "--global-vars",
    nargs="+",
    default=["all"],
    help="Global variables to save, or 'all' to save all non-jet variables as global variables."
    + "\nIf the value is one of the predefined uppercase collection groups (e.g. 'GLOBAL_COLLECTIONS_SEPARATE_HIGGS_VBF'), it will be replaced by the corresponding list of variables defined in collections_coffea_to_h5_direct.py.",
)
p.add_argument(
    "-jg",
    "--jet-like-global-vars",
    nargs="+",
    default=[],
    help="Jet-like collections to save as unpacked 1-D global variables (e.g. Jet_1, Jet_2 …)."
    + "\nIf the value is one of the predefined uppercase collection groups (e.g. 'JET_LIKE_GLOBAL_HIGGS_ORDERED'), it will be replaced by the corresponding list defined in collections_coffea_to_h5_direct.py.",
)
p.add_argument(
    "-m", "--max-jets", nargs="+", type=int, default=[5, 5], help="Max jets to keep"
)
p.add_argument("-tf", "--train-frac", type=float, default=0.8, help="Train fraction")
p.add_argument(
    "-ns", "--no-shuffle", action="store_true", help="Disable data shuffling"
)
p.add_argument(
    "-n",
    "--norm-weights",
    action="store_true",
    help="Normalize weights divided by sum_genweights",
)
p.add_argument(
    "-bw",
    "--balance-weights",
    choices=["none", "class", "sample"],
    default="none",
    help="Instead of normalizing weights by sum_genweights, rescale by a target computed "
    "from sum(|weight|) after high-weight filtering (if enabled). "
    "'class': every class ends up with the same total sum(|weight|)=1, aggregated over "
    "all samples/datasets in that class (matches the old --balance-class-weights). "
    "'sample': every individual dataset/sample is balanced on its own; see "
    "--balance-sample-scope for how classes are treated. "
    "Mutually exclusive with --norm-weights.",
)
p.add_argument(
    "--balance-sample-scope",
    choices=["global", "within-class", "custom"],
    default="global",
    help="Only used when --balance-weights=sample. "
    "'global': every sample is normalized independently to sum(|weight|)=1, regardless "
    "of class; classes with more samples end up with a larger total. "
    "'within-class': samples are still individually balanced to each other, but each "
    "class's aggregate total is additionally forced to be equal across classes "
    "(sum(|weight|)=1 per class, split evenly among its samples).",
)
p.add_argument(
    "-rw",
    "--remove-high-weights",
    action="store_true",
    help="Remove events with very high weights (only applies to regions containing 'post' in name). "
    "Threshold is set dynamically (N x median of |w|) unless --weight-threshold is given.",
)
p.add_argument(
    "-acwf",
    "--all-cat-weight-filter",
    action="store_true",
    help="Remove events with very high weights (from all categories). "
    "Threshold is set dynamically (N x median of |w|) unless --weight-threshold is given.",
)
p.add_argument(
    "--weight-threshold",
    type=float,
    default=None,
    help="Fixed absolute threshold for high-weight removal. If not set, a dynamic threshold is used.",
)
p.add_argument(
    "--weight-threshold-factor",
    type=float,
    default=10.0,
    help="Multiplicative factor on median(|w|) used as dynamic threshold (default: 10). "
    "Ignored if --weight-threshold is set.",
)
p.add_argument(
    "-wc",
    "--weight-columns",
    nargs="+",
    default=[],
    metavar="CLASS:COLUMN",
    help="Column saved as WEIGHTS/weight for a class label, instead of 'weight' (e.g. "
    "'DATA:events_morphing_weight'). With --balance-weights the datasets of such a class "
    "are normalized together, so that the relative weights of its events are kept.",
)
p.add_argument(
    "-nwt",
    "--neg-weight-treatment",
    choices=["none", "zero", "abs"],
    default="none",
    help="treatment for negative weights options: ['none', 'zero', 'abs'], default = none.",
)
p.add_argument(
    "-gr",
    "--global-regroup",
    default=None,
    help="Name of a group of global_regroup_dict in collections_coffea_to_h5_direct.py "
    "(e.g. 'VBF_PAIR_GLOBAL'): the global variables it lists are moved to the group "
    "it gives them, on top of how they are saved otherwise.",
)
p.add_argument(
    "-gm",
    "--global-mask",
    action="store_true",
    help="Write a MASK for every global collection (INPUTS/<collection>/MASK), "
    "jet-like global ones included. An event is masked (False) for a collection "
    "when all the variables of that collection are equal to the pad value, so "
    "that SPANet ignores the collection in that event instead of reading the pad "
    "value as a real input.",
    default=False,
)
p.add_argument(
    "--novars",
    action="store_true",
    help="If true, old save format without saved variations is expected",
    default=False,
)
p.add_argument(
    "-ds",
    "--downsample",
    nargs="+",
    default=[],
    metavar="CLASS:VALUE",
    help="Downsample a class, keeping either a percentage of its events ('<class label>:<p>%%', "
    "e.g. 'DATA:10%%') or a total number of events ('<class label>:<N>', e.g. 'DATA:100000'). "
    "If the class is made of several datasets, the events kept are split among them "
    "proportionally to their number of events and chosen at random inside each dataset, "
    "so that the distributions of the class are not biased. The events removed by the "
    "high-weight filter are not counted. The weights of the kept events are scaled up by "
    "(events before)/(events kept) of their dataset, to keep the sum of weights "
    "(see --downsample-keep-weights).",
)
p.add_argument(
    "--downsample-keep-weights",
    action="store_true",
    help="With --downsample, do not scale up the weights of the kept events.",
    default=False,
)
p.add_argument(
    "--downscale_training",
    action="store_true",
    help="Downscale the training fraction of the background by a factor 33398/1629245 (mixed vs. 2b)",
    default=False,
)


args = p.parse_args()

if args.norm_weights and args.balance_weights != "none":
    p.error("--norm-weights and --balance-weights are mutually exclusive.")

# {class index: weight column}
weight_columns = {}
for item in args.weight_columns:
    label, _, column = item.partition(":")
    if label not in args.class_labels or not column:
        p.error(
            f"--weight-columns: '{item}' is not <class label>:<column>, with one of "
            f"the class labels {args.class_labels}"
        )
    weight_columns[args.class_labels.index(label)] = column
args.weight_columns = weight_columns

# {class index: ("percent", value) or ("events", value)}
args.downsample = parse_downsample(args.downsample, args.class_labels, p.error)

RESONANCES = dict(RESONANCES_DICT[args.resonances], **EXTRA_RESONANCES)

# -----------------------------------------------------------------------------
# Utilities
# -----------------------------------------------------------------------------


def is_awkward(x):
    return isinstance(x, (ak.Array, ak.Record))


def create_resonances_targets_from_provenance(jets_prov, max_jets, resonances=None):
    """
    Parameters
    ----------
    jets_prov : awkward.Array
        Shape (Nevents, Njets), provenance labels:
          1 → h1
          2 → h2
          3 → VBF
          pad value → invalid / padded
    max_jets : int

    Returns
    -------
    dict with keys:
      ("h1", "b1"), ("h1", "b2"), ("h2", "b3"), ("h2", "b4"), ("vbf", "q1"), ("vbf", "q2")
    Each value is a numpy array of shape (Nevents,) with jet indices or -1
    """

    # local jet indices per event
    if max_jets <= 1:
        jets_prov = ak.singletons(jets_prov)
    indices = ak.local_index(jets_prov)

    targets = {}

    for resonance, (prov_id, labels) in RESONANCES.items():
        if resonance not in args.resonance_list:
            continue
        if resonances is not None and resonance not in resonances:
            continue

        # mask jets belonging to this resonance
        mask = jets_prov == prov_id

        # pick jet indices, pad to exactly 2, fill missing with -1
        idx = ak.fill_none(ak.pad_none(indices[mask], max_jets, axis=1), -1)

        if isinstance(labels, str):
            labels = [labels]
        for i in range(len(labels)):
            idx_i = idx[:, i]
            idx_i = ak.where(idx_i < max_jets, idx_i, -1)
            targets[(resonance, labels[i])] = ak.to_numpy(idx_i)
    return targets


def create_dummy_targets(N, tr_targets, te_targets, train_mask, test_mask, shuffle):
    idx = 0
    for key in args.resonance_list:
        for label in RESONANCES[key][1]:
            arr = np.full(N, idx, dtype=np.int64)
            write_block_split(
                tr_targets,
                te_targets,
                [key, label],
                arr,
                train_mask,
                test_mask,
                shuffle,
            )
            idx += 1


def unflatten_to_jagged(flat, counts):
    """flat: 1D array of length sum(counts)
    counts: 1D int array of length Nevents
    returns: awkward jagged array (Nevents, Nj)
    """
    counts = np.asarray(counts).astype(np.int64)

    if flat.ndim != 1:
        raise ValueError(f"Expected flat 1D array, got shape {flat.shape}")
    if counts.ndim != 1:
        raise ValueError(f"Expected 1D counts array, got shape {counts.shape}")
    if flat.shape[0] != int(counts.sum()):
        raise ValueError("Flat length != sum(counts)")

    return ak.unflatten(flat, counts)


def pad_clip_jets(jets, max_jets):

    # replace coffea padding to h5 padding
    jets = ak.where(jets == COFFEA_PADDING_VALUE, H5_PADDING_VALUE, jets)

    # Awkward jagged
    if is_awkward(jets):
        if max_jets <= 1:
            jets = ak.singletons(jets)
        padded = ak.pad_none(jets, max_jets, axis=1, clip=True)
        dense = ak.to_numpy(ak.fill_none(padded, H5_PADDING_VALUE))
        return dense

    arr = np.asarray(jets)

    # Ragged numpy object → awkward
    if arr.dtype == object and arr.ndim == 1:
        jets_ak = ak.Array(arr)
        padded = ak.pad_none(jets_ak, max_jets, axis=1, clip=True)
        dense = ak.to_numpy(ak.fill_none(padded, H5_PADDING_VALUE))
        return dense

    # Dense numpy
    if arr.ndim < 2:
        raise ValueError(f"Invalid jet array shape {arr.shape}")

    N, Nj = arr.shape[:2]
    use = min(Nj, max_jets)

    out = np.full((N, max_jets) + arr.shape[2:], H5_PADDING_VALUE, dtype=arr.dtype)
    out[:, :use, ...] = arr[:, :use, ...]

    return out


def infer_collection_and_var(name):
    """Rules:
    - if name starts with "events_", treat as Event-level collection "Event"
    - else split into (collection, var) by first underscore, EXCEPT keep-together collections
      e.g. "HH_pt" -> ("HH", "pt")
           "add_jet1pt_pt" -> ("add_jet1pt", "pt")
    - if no underscore, put it under Event-level "Event"
    """
    if name.startswith("events_"):
        return "Event", name[len("events_") :]

    for c in KEEP_TOGETHER_COLLECTIONS:
        if name.startswith(c + "_"):
            return c, name[len(c) + 1 :]

    if "_" in name:
        return name.split("_", 1)

    return "Event", name


def is_data_dataset(dataset_key):
    return "DATA" in dataset_key


def is_mc_only_column(name):
    return any(pattern in name for pattern in MC_ONLY_COLUMN_PATTERNS)


def class_label_matches(label, dataset_key):
    """True if the dataset key matches the class label, case-insensitive.

    A label without `*` matches when it is contained in the key (e.g. 'GluGlu').
    A label with `*` is a pattern in which `*` stands for any characters, searched
    in the key: 'GluGlu*2024' matches 'GluGlutoHHto4B_kl-1p00_kt-1p00_c2-0p00_2024'
    and not the same sample of 2025, 'DATA*2024*EraI' only the 2024 era I data."""
    if "*" not in label:
        return label.lower() in dataset_key.lower()
    pattern = ".*".join(re.escape(part) for part in label.split("*"))
    return re.search(pattern, dataset_key, flags=re.IGNORECASE) is not None


def dataset_matches_class_labels(dataset_key, class_labels):
    """True if the dataset key matches any class label (always True if no class labels)."""
    if not class_labels:
        return True
    return any(class_label_matches(lbl, dataset_key) for lbl in class_labels)


def dataset_to_class_index(dataset_key, class_labels):
    # without class labels every dataset belongs to the same (single) class
    if not class_labels:
        return 0
    for idx, lbl in enumerate(class_labels):
        if class_label_matches(lbl, dataset_key):
            return idx
    raise ValueError(f"Dataset key '{dataset_key}' does not match any class label")


def get_permutation(N):
    global _permutations
    if N not in _permutations:
        rng = np.random.default_rng(SEED)
        _permutations[N] = rng.permutation(N)
    return _permutations[N]


def cast_floats32(x):
    x = np.array(x)
    if np.issubdtype(x.dtype, np.floating):
        return x.astype(np.float32, copy=False)
    return x


def cast_int64(x):
    x = np.array(x)
    if np.issubdtype(x.dtype, np.integer):
        return x.astype(np.int64, copy=False)
    return x


def extract_param_value(s, param):
    """
    Extract a parameter value from a string.

    Parameters
    ----------
    s : str
        Input string.
    param : str
        Parameter name to extract (e.g. 'kl', 'CV', 'C2V', 'C3', 'kt').

    Returns
    -------
    float or None
        Extracted value or None if not found.
    """

    # pattern allows "-" or "_" after param name
    pattern = rf"{param}[-_]([mp0-9]+)"

    match = re.search(pattern, s)
    if not match:
        return None

    value_str = match.group(1)

    # convert encoding: m -> -, p -> .
    value_str = value_str.replace("m", "-").replace("p", ".")

    return float(value_str)


# -----------------------------------------------------------------------------
# HDF5 helpers
# -----------------------------------------------------------------------------


def add_column_to_group(group, path, data, shuffle, compression="gzip"):
    """Create or append to a resizable dataset located at group/<path_parts...>.
    data: numpy array, first dimension is N (events)
    """
    for p in path[:-1]:
        group = group.require_group(p)

    name = path[-1]
    data = np.asarray(data)

    if data.dtype == object:
        raise TypeError(f"Object dtype at {'/'.join(path)}")

    if name not in group:
        dset = group.create_dataset(
            name,
            data=data,
            maxshape=(None,) + data.shape[1:],
            chunks=True,
            compression=compression,
            shuffle=False,
        )
    else:
        dset = group[name]
        old = dset.shape[0]
        dset.resize((old + data.shape[0],) + dset.shape[1:])
        dset[old:] = data

    if shuffle:
        full = dset[()]
        full = full[get_permutation(len(full))]
        dset[...] = full


def write_block_split(train, test, path, data, train_mask, test_mask, shuffle):
    """Append split slices of `data` to train/test datasets."""
    add_column_to_group(train, path, data[train_mask], shuffle)
    add_column_to_group(test, path, data[test_mask], shuffle)


def update_global_mask(global_masks, coll, values):
    """Mark as real the events where this variable of the global collection
    `coll` is not the h5 pad value: an event is real for the collection when
    at least one of its variables is not padded."""
    real = np.asarray(values) != H5_PADDING_VALUE
    if coll in global_masks:
        global_masks[coll] = global_masks[coll] | real
    else:
        global_masks[coll] = real


def get_parquet_save_directory(input_parquet):
    config_json_path = os.path.join(os.path.dirname(input_parquet), "config.json")

    with open(config_json_path, "r") as f:
        config = json.load(f)
    col_dir = config["workflow"]["workflow_options"]["dump_columns_as_arrays_per_chunk"]
    # Strip the redirector (e.g. root://t3dcachedb03.psi.ch:1094/) from the path if it exists
    if col_dir is not None and "://" in col_dir:
        col_dir = col_dir.split("://")[-1].split("/", 1)[-1]
        col_dir = "/" + col_dir.split("/", 1)[-1]

    return col_dir


def get_partial_columns(dset):
    """{column: number of files without it} for the columns of a pyarrow parquet
    dataset which are not in all its files. pyarrow reads all the files with the
    schema of one of them, so such a column would be filled with nulls (NaN/0 in
    the h5) in the files without it."""
    files_columns = [set(f.physical_schema.names) for f in dset.get_fragments()]
    all_columns = set().union(*files_columns)
    return {
        c: sum(c not in cols for cols in files_columns)
        for c in all_columns
        if any(c not in cols for cols in files_columns)
    }


def check_columns_in_all_files(names, partial_columns, where):
    """Raise an error if a requested column (or a column of a requested
    collection, `<name>_*`) is not in all the parquet files."""
    bad = {
        c: n
        for c, n in partial_columns.items()
        if any(c == name or c.startswith(f"{name}_") for name in names)
    }
    if bad:
        raise ValueError(
            f"\n\nERROR: the requested columns below are not in all the parquet files of {where}:\n"
            + "\n".join(f"    {c}: missing in {n} files" for c, n in sorted(bad.items()))
            + "\nThey would be saved as NaN/0 in the h5. The parquet directory probably mixes "
            "the files of different PocketCoffea runs (e.g. same `save_chunk`): keep only "
            "the files of the run of the coffea file.\n"
        )


def get_datasets_and_categories(accumulator):
    """Return the datasets and categories stored in the coffea accumulator (from the cutflow)."""
    cutflow = accumulator.get("cutflow", {})
    datasets = set(cutflow.get("initial", {}).keys()) | set(
        accumulator.get("sum_genweights", {}).keys()
    )
    categories = set(cutflow.keys()) - {"initial", "skim", "presel"}
    return datasets, categories


def load_cols_parquet(rootdir, datasets=None, categories=None):
    """Load the parquet columns from rootdir/dataset/region/variation/.
    If `datasets` / `categories` are given, only those are loaded."""
    cols = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    rootdir = pathlib.Path(rootdir)

    # Expected structure: rootdir/dataset/region/variation/
    for dataset_dir in rootdir.iterdir():
        if not dataset_dir.is_dir():
            continue
        if datasets and dataset_dir.name not in datasets:
            continue

        for region_dir in dataset_dir.iterdir():
            if not region_dir.is_dir():
                continue
            if categories and region_dir.name not in categories:
                continue

            for variation_dir in region_dir.iterdir():
                if not variation_dir.is_dir():
                    continue

                print(
                    f"Loading parquet dataset from dataset '{dataset_dir.name}', region '{region_dir.name}', variation '{variation_dir.name}'"
                )
                cols[dataset_dir.name][dataset_dir.name][region_dir.name][
                    variation_dir.name
                ] = ds.dataset(variation_dir, format="parquet")

    return cols


# -----------------------------------------------------------------------------
# Main conversion
# -----------------------------------------------------------------------------


def coffea_to_h5(
    coffea_path,
    h5_path,
    regions,
    class_labels,
    jet_collections,
    global_variables,
    jet_like_global_variables,
    max_jets,
    train_frac,
    do_data_shuffling,
    global_regroup=None,
    columns_key="columns",
    weight_name="weight",
):
    """Convert the columns from coffea to h5 format to use as SPANet inputs."""
    # without class labels all the datasets are saved in a single region
    # and no CLASSIFICATIONS group is written
    save_classification = bool(class_labels)
    if not save_classification and len(regions) != 1:
        raise ValueError(
            f"No class labels given but {len(regions)} regions were given ({regions}): "
            "without class labels all the datasets are saved from a single region, "
            "so exactly one region has to be passed with --regions."
        )

    accumulator = coffea.util.load(coffea_path)
    cols = accumulator[columns_key]
    sum_genweights = accumulator["sum_genweights"]

    if cols != {}:
        # key the columns by dataset, as the ones read from parquet, so that the
        # class labels are matched against the dataset names (which hold the
        # year, e.g. 'GluGlu*2024'), and keep only the datasets matching them
        cols = {
            dataset: {dataset: dataset_cols}
            for sample_cols in cols.values()
            for dataset, dataset_cols in sample_cols.items()
            if dataset_matches_class_labels(dataset, class_labels)
        }
        if not cols:
            raise ValueError(
                f"No dataset in the coffea file matches the class labels {class_labels}"
            )
    else:
        rootdir = get_parquet_save_directory(coffea_path)
        print("Empty columns, trying to read from parquet files from:", rootdir)
        datasets, categories = get_datasets_and_categories(accumulator)
        # load only the datasets matching the class labels
        datasets = {
            d for d in datasets if dataset_matches_class_labels(d, class_labels)
        }
        if not datasets:
            raise ValueError(
                f"No dataset in the coffea file matches the class labels {class_labels}"
            )
        print("Loading only datasets:", sorted(datasets))
        print("Loading only categories:", sorted(categories))
        cols = load_cols_parquet(rootdir, datasets, categories)
        # every dataset of the coffea file has to be found in the parquet directory
        if datasets - set(cols):
            raise ValueError(
                f"No parquet files found in {rootdir} for the datasets: {sorted(datasets - set(cols))}"
            )

    has_data = any(is_data_dataset(skey) for skey in cols)
    has_mc = any(not is_data_dataset(skey) for skey in cols)
    if has_data:
        print(
            f"Data datasets found: dropping the MC-only columns matching "
            f"{MC_ONLY_COLUMN_PATTERNS} for every dataset"
        )

    weight_norm_map = None
    if args.balance_weights != "none":
        weight_norm_map, class_abs_sum, n_samples_per_class = compute_weight_norm_map(
            cols,
            regions,
            class_labels,
            weight_name,
            args.balance_weights,
            args.balance_sample_scope,
            args.neg_weight_treatment,
            args,
            dataset_to_class_index,
        )
        print()
        print("-" * 80)
        print(
            f"Balancing weights (mode={args.balance_weights}, sample_scope={args.balance_sample_scope})"
        )
        print("sum(|weight|) per class (post-filtering, before balancing):")
        for idx, total in sorted(class_abs_sum.items()):
            label = class_labels[idx] if idx < len(class_labels) else str(idx)
            print(
                f"  class {idx} ({label}): sum(|weight|) = {total:.6f}, n_samples = {n_samples_per_class[idx]}"
            )

    path_base = os.path.splitext(h5_path)[0]
    out_dir_name = os.path.dirname(h5_path)
    if out_dir_name:
        os.makedirs(out_dir_name, exist_ok=True)

    if (
        len(jet_collections) == 1
        and jet_collections[0].isupper()
        and jet_collections[0] in jet_collections_dict
    ):
        jet_collections = jet_collections_dict[jet_collections[0]]

    if (
        len(jet_like_global_variables) == 1
        and jet_like_global_variables[0].isupper()
        and jet_like_global_variables[0] in jet_like_global_collections_dict
    ):
        jet_like_global_variables = jet_like_global_collections_dict[
            jet_like_global_variables[0]
        ]

    if global_regroup is None:
        regroup = {}
    elif global_regroup in global_regroup_dict:
        regroup = global_regroup_dict[global_regroup]
    else:
        raise ValueError(
            f"Unknown global regroup '{global_regroup}'; global_regroup_dict holds: "
            f"{', '.join(sorted(global_regroup_dict)) or 'nothing'}"
        )
    regrouped_found = set()

    # {(skey, dataset): (keep_mask, n_eligible, n_keep)} for the downsampled classes,
    # computed once so that every jet collection group keeps the same events
    downsample_masks = compute_downsample_masks(
        cols,
        regions,
        class_labels,
        weight_name,
        args.downsample,
        args,
        dataset_to_class_index,
        SEED,
    )

    for j, jet_coll_group in enumerate(jet_collections):

        # initialize the random numbers for every collection
        # so that the order remains the same
        rng = np.random.default_rng(SEED)

        # make sure jet_coll_group is a dictionary and put default values
        if type(jet_coll_group) != dict:
            jet_coll_group = {
                jet_coll_group: {
                    "saved_name": "Jet",
                    "max_num_jets": max_jets[j],
                    "resonances": list(RESONANCES_DICT[args.resonances].keys()),
                    "prov_key": "provenance",
                }
            }

        jet_coll_group_str = "_".join(list(jet_coll_group.keys()))

        if has_data and any(is_mc_only_column(c) for c in jet_coll_group):
            print(
                f"\nWARNING: skipping jet collection group {jet_coll_group_str}: "
                "it contains MC-only (pt-flattened) collections not saved for data"
            )
            continue

        h5_tr = f"{path_base}{jet_coll_group_str}_train.h5"
        h5_te = f"{path_base}{jet_coll_group_str}_test.h5"

        print(
            "\n\n\n######################################################################"
        )
        print("SAVING JET COLLECTION GROUP:", jet_coll_group_str)
        print(
            "#######################################################################\n"
        )

        with h5py.File(h5_tr, "w") as ftr, h5py.File(h5_te, "w") as fte:

            def mk(f):
                return (
                    f.create_group("INPUTS"),
                    f.create_group("WEIGHTS"),
                    (
                        f.create_group("CLASSIFICATIONS")
                        if save_classification
                        else None
                    ),
                    f.create_group("TARGETS"),
                )

            tr_in, tr_w, tr_c, tr_t = mk(ftr)
            te_in, te_w, te_c, te_t = mk(fte)

            # name of every class index of CLASSIFICATIONS/EVENT/class: the
            # class label at position i is the process of class i
            if save_classification:
                for f in (ftr, fte):
                    f.attrs[CLASS_LABELS_ATTR] = [str(lbl) for lbl in class_labels]

            sample_keys = list(cols.keys())
            for i, skey in enumerate(sample_keys):
                # shuffle only on the last dataset to avoid multiple shufflings
                shuffle = do_data_shuffling and (i == len(sample_keys) - 1)

                class_idx = dataset_to_class_index(skey, class_labels)
                region = regions[class_idx]
                weight_column = args.weight_columns.get(class_idx, weight_name)

                for dataset in cols[skey]:
                    if region not in cols[skey][dataset]:
                        raise ValueError(
                            f"Region '{region}' not found for dataset '{skey}' dataset '{dataset}'"
                        )

                    if args.novars:
                        payload = cols[skey][dataset][region]
                    else:
                        variation = "nominal"
                        payload = cols[skey][dataset][region][variation]

                    # columns not in every parquet file: {column: number of files without it}
                    partial_columns = {}
                    # if pyarrow dataset, convert to table to obtain the arrays
                    if type(payload) == pyarrow._dataset.FileSystemDataset:
                        partial_columns = get_partial_columns(payload)
                        payload = payload.to_table()
                        payload_columns = payload.schema.names
                        payload = {
                            key: np.array(payload[key]) for key in payload_columns
                        }
                    else:
                        payload = {key: values.value for key, values in payload.items()}
                        payload_columns = list(payload.keys())

                    if has_data:
                        payload_columns = [
                            c for c in payload_columns if not is_mc_only_column(c)
                        ]
                    if has_mc:
                        payload_columns = [
                            c
                            for c in payload_columns
                            if not any(p in c for p in DATA_ONLY_COLUMN_PATTERNS)
                        ]

                    # the requested jet collections and the weight have to be in all the files
                    check_columns_in_all_files(
                        [weight_column] + list(jet_coll_group),
                        partial_columns,
                        f"{skey} {dataset} {region}",
                    )

                    # crash if no event is loaded (no parquet files, no columns, empty files, ...)
                    if (
                        weight_column not in payload
                        or len(payload[weight_column]) == 0
                    ):
                        raise ValueError(
                            f"No events loaded for {skey} {dataset} {region} (no parquet "
                            f"files, no '{weight_column}' column or empty files)"
                        )

                    w = payload[weight_column]
                    N = len(w)

                    w, weight_mask, apply_weight_filter = process_weights(
                        w,
                        region,
                        payload,
                        sum_genweights,
                        dataset,
                        weight_norm_map,
                        skey,
                        class_idx,
                        args,
                    )

                    if (
                        save_classification
                        and class_idx == 0
                        and args.downscale_training
                    ):
                        train_frac_sample = train_frac * 33398 / 1629245
                    else:
                        train_frac_sample = train_frac
                    train_mask = (
                        rng.random(N) < train_frac_sample
                        if shuffle
                        else np.arange(N) < int(N * train_frac_sample)
                    )
                    test_mask = ~train_mask
                    if apply_weight_filter:
                        train_mask = train_mask & weight_mask
                        test_mask = test_mask & weight_mask

                    if (skey, dataset) in downsample_masks:
                        keep_mask, n_eligible, n_keep = downsample_masks[
                            (skey, dataset)
                        ]
                        if len(keep_mask) != N:
                            raise ValueError(
                                f"Downsampling mask of {skey} {dataset} has "
                                f"{len(keep_mask)} events instead of {N}"
                            )
                        train_mask = train_mask & keep_mask
                        test_mask = test_mask & keep_mask
                        if not args.downsample_keep_weights and n_keep > 0:
                            scale = n_eligible / n_keep
                            print(
                                f"Downsampling {skey} {dataset}: keeping {n_keep}/"
                                f"{n_eligible} events, weights scaled by {scale:.6f}"
                            )
                            w = w * scale
                        else:
                            print(
                                f"Downsampling {skey} {dataset}: keeping {n_keep}/"
                                f"{n_eligible} events, weights not scaled"
                            )

                    _event_counts[jet_coll_group_str][dataset][0] += int(
                        np.sum(train_mask)
                    )
                    _event_counts[jet_coll_group_str][dataset][1] += int(
                        np.sum(test_mask)
                    )

                    print()
                    print("-" * 80)
                    print(
                        f"DEBUG: checking excluded weights: {list(w[~train_mask & ~test_mask][:20])}"
                    )

                    write_block_split(
                        tr_w,
                        te_w,
                        ["weight"],
                        cast_floats32(w),
                        train_mask,
                        test_mask,
                        shuffle,
                    )

                    if save_classification:
                        cls = np.full(N, class_idx, dtype=np.int64)
                        write_block_split(
                            tr_c,
                            te_c,
                            ["EVENT", "class"],
                            cls,
                            train_mask,
                            test_mask,
                            shuffle,
                        )
                    # {global collection: (N,) bool}, True where the event is real
                    global_masks = {}
                    # global [collection, variable] written for this dataset, so
                    # that two columns can not be written to the same place
                    written_globals = set()
                    # the dummy targets do not depend on the jet collection
                    dummy_targets_written = False

                    for jet_i, (jet_coll, jet_info_dict) in enumerate(
                        jet_coll_group.items()
                    ):

                        jet_counts = None
                        jetN = f"{jet_coll}_N"
                        if jetN in payload_columns:
                            jet_counts = payload[jetN]
                            jet_pt = unflatten_to_jagged(
                                np.array(payload[f"{jet_coll}_pt"]),
                                jet_counts,
                            )
                        elif jet_info_dict["max_num_jets"] <= 1:
                            jet_pt = ak.singletons(ak.Array(payload[f"{jet_coll}_pt"]))
                        else:
                            jet_pt = ak.Array(payload[f"{jet_coll}_pt"])

                        # Define the jet mask
                        mask_jet_pt = (
                            ak.to_numpy(
                                ak.fill_none(
                                    ak.pad_none(
                                        jet_pt,
                                        jet_info_dict["max_num_jets"],
                                        clip=True,
                                    ),
                                    COFFEA_PADDING_VALUE,
                                )
                            )
                            != COFFEA_PADDING_VALUE
                        )

                        # check that there are at least min_num_jets jets in the event
                        if np.any(
                            np.sum(mask_jet_pt, axis=1)
                            < jet_info_dict.get("min_num_jets", MIN_NUM_JETS)
                        ):
                            raise ValueError(
                                f"Event has less than {jet_info_dict.get('min_num_jets', MIN_NUM_JETS)} jets. Check dataset {dataset}"
                            )

                        jet_mask_written = False

                        # Create the Targets
                        prov_key = f"{jet_coll}_{jet_info_dict['prov_key']}"
                        if prov_key in payload_columns:
                            if jet_counts is not None:
                                jets_prov = unflatten_to_jagged(
                                    np.array(payload[prov_key]), jet_counts
                                )
                            else:
                                jets_prov = ak.Array(payload[prov_key])

                            # Split train / test *before* creating targets
                            prov_tr = jets_prov[train_mask]
                            prov_te = jets_prov[test_mask]

                            targets_tr = create_resonances_targets_from_provenance(
                                prov_tr,
                                jet_info_dict["max_num_jets"],
                                jet_info_dict["resonances"],
                            )
                            targets_te = create_resonances_targets_from_provenance(
                                prov_te,
                                jet_info_dict["max_num_jets"],
                                jet_info_dict["resonances"],
                            )

                            for (r, q), arr in targets_tr.items():
                                add_column_to_group(
                                    tr_t, [r, q], cast_int64(arr), shuffle
                                )

                            for (r, q), arr in targets_te.items():
                                add_column_to_group(
                                    te_t, [r, q], cast_int64(arr), shuffle
                                )
                        elif not dummy_targets_written:
                            create_dummy_targets(
                                N, tr_t, te_t, train_mask, test_mask, shuffle
                            )
                            dummy_targets_written = True

                        for name in payload_columns:
                            arr = payload[name]

                            if name in (weight_name, weight_column):
                                continue

                            coll, var = infer_collection_and_var(name)
                            arr_u = arr
                            is_jet = coll == jet_coll and var != "N"

                            if (
                                (
                                    name in global_variables
                                    or (
                                        "all" in global_variables
                                        and f"{coll}_N" not in payload_columns
                                    )
                                )
                                and jet_i == 0
                                and type(arr_u[0]) is not np.ndarray
                            ):
                                is_global = True
                                glob_coll = coll
                                glob_var = var
                            elif (
                                (
                                    len(global_variables) == 1
                                    and global_variables[0].isupper()
                                    and global_variables[0] in global_collections_dict
                                    and (
                                        (
                                            name
                                            in global_collections_dict[
                                                global_variables[0]
                                            ][j]
                                            and isinstance(
                                                global_collections_dict[
                                                    global_variables[0]
                                                ][j][name],
                                                dict,
                                            )
                                        )
                                        or (
                                            global_collections_dict[
                                                global_variables[0]
                                            ][j].get("__save_all_remaining__", False)
                                            and f"{coll}_N" not in payload_columns
                                        )
                                    )
                                )
                                and jet_i == 0
                                and type(arr_u[0]) is not np.ndarray
                            ):
                                coll_dict = global_collections_dict[
                                    global_variables[0]
                                ][j]
                                if name in coll_dict and isinstance(
                                    coll_dict[name], dict
                                ):
                                    if (
                                        "PtFlatten" in jet_coll
                                        and "PtFlatten" not in name
                                    ) or (
                                        "PtFlatten" not in jet_coll
                                        and "PtFlatten" in name
                                    ):
                                        global _pt_flatten_mixing_warned
                                        _pt_flatten_mixing_warned = True
                                        print(
                                            f"WARNING: Mixing pt-flatten and non-pt-flatten collections! \nMaybe need to change the global variable configuration, maybe you just need to reorder the global variables."
                                        )
                                    is_global = True
                                    glob_coll = coll_dict[name]["saved_name_coll"]
                                    glob_var = coll_dict[name]["saved_name_var"]
                                else:
                                    is_global = True
                                    glob_coll = coll
                                    glob_var = var
                            else:
                                is_global = False
                                glob_coll = None
                                glob_var = None

                            if is_global and name in regroup:
                                regrouped_found.add(name)
                                glob_coll = regroup[name]["saved_name_coll"]
                                if regroup[name].get("saved_name_var") is not None:
                                    glob_var = regroup[name]["saved_name_var"]
                                print(
                                    f"Regrouping global {name} -> [{glob_coll}, {glob_var}]"
                                )

                            if is_global:
                                if (glob_coll, glob_var) in written_globals:
                                    raise ValueError(
                                        f"Global variable {name} would be written to "
                                        f"[{glob_coll}, {glob_var}], which already holds "
                                        "another column; check the saved names of "
                                        "global_collections_dict / global_regroup_dict"
                                    )
                                written_globals.add((glob_coll, glob_var))

                            if is_global:
                                check_columns_in_all_files(
                                    [name], partial_columns, f"{skey} {dataset} {region}"
                                )

                            if is_jet or is_global:
                                print(
                                    f"Processing {skey} {dataset} {region} variable {name} with shape {arr_u.shape} (jet: {is_jet}, global: {is_global})"
                                )

                            if is_jet:
                                jets = (
                                    unflatten_to_jagged(arr_u, jet_counts)
                                    if arr_u.ndim == 1 and jet_counts is not None
                                    else ak.Array(arr_u)
                                )

                                jtr, jte = jets[train_mask], jets[test_mask]
                                mtr, mte = (
                                    mask_jet_pt[train_mask],
                                    mask_jet_pt[test_mask],
                                )
                                dtr = pad_clip_jets(jtr, jet_info_dict["max_num_jets"])
                                dte = pad_clip_jets(jte, jet_info_dict["max_num_jets"])

                                add_column_to_group(
                                    tr_in,
                                    [jet_info_dict["saved_name"], var],
                                    cast_floats32(dtr),
                                    shuffle,
                                )
                                add_column_to_group(
                                    te_in,
                                    [jet_info_dict["saved_name"], var],
                                    cast_floats32(dte),
                                    shuffle,
                                )

                                if not jet_mask_written:
                                    add_column_to_group(
                                        tr_in,
                                        [jet_info_dict["saved_name"], "MASK"],
                                        mtr,
                                        shuffle,
                                    )
                                    add_column_to_group(
                                        te_in,
                                        [jet_info_dict["saved_name"], "MASK"],
                                        mte,
                                        shuffle,
                                    )
                                    jet_mask_written = True

                            elif is_global:
                                # replace coffea padding to h5 padding
                                arr_u = ak.where(
                                    arr_u == COFFEA_PADDING_VALUE,
                                    H5_PADDING_VALUE,
                                    arr_u,
                                )
                                arr_u = cast_floats32(arr_u)
                                update_global_mask(global_masks, glob_coll, arr_u)
                                write_block_split(
                                    tr_in,
                                    te_in,
                                    [glob_coll, glob_var],
                                    arr_u,
                                    train_mask,
                                    test_mask,
                                    shuffle,
                                )

                    # Jet-like global variables: unpack per-jet into 1-D global vars
                    for jlg_entry in jet_like_global_variables:
                        for jlg_coll, jlg_info in jlg_entry.items():
                            n_var = jlg_info["n_var"]
                            is_padded_2d = n_var is None or n_var not in payload_columns
                            if is_padded_2d and n_var is not None:
                                matching = [
                                    c
                                    for c in payload_columns
                                    if jlg_coll.lower() in c.lower()
                                ]
                                print(
                                    f"INFO: '{n_var}' not found, treating '{jlg_coll}' as 2D padded. Columns: {matching}"
                                )
                            for var_name in payload_columns:
                                var_coll, var = infer_collection_and_var(var_name)
                                if var_coll != jlg_coll or var == "N":
                                    continue
                                saved_var_base = (
                                    jlg_info["saved_name_var"]
                                    if jlg_info["saved_name_var"] is not None
                                    else var_coll
                                )
                                arr_jlg = np.array(payload[var_name])
                                if is_padded_2d:
                                    max_jets = jlg_info["max_jets"]
                                    arr_jlg = np.stack(arr_jlg)
                                    # arr_jlg = arr_jlg.reshape(-1, max_jets)
                                    # n_jets = arr_jlg.shape[1]
                                    # breakpoint()
                                    for idx in range(max_jets):
                                        per_jet = ak.Array(arr_jlg[:, idx])
                                        per_jet = ak.where(
                                            per_jet == COFFEA_PADDING_VALUE,
                                            H5_PADDING_VALUE,
                                            per_jet,
                                        )
                                        out_coll = f"{saved_var_base}_{idx}"
                                        print(
                                            f"Processing jet-like global {var_name}[{idx}] -> [{out_coll}, {var}]"
                                        )
                                        per_jet = cast_floats32(per_jet)
                                        update_global_mask(
                                            global_masks, out_coll, per_jet
                                        )
                                        write_block_split(
                                            tr_in,
                                            te_in,
                                            [out_coll, var],
                                            per_jet,
                                            train_mask,
                                            test_mask,
                                            shuffle,
                                        )
                                else:
                                    raise ValueError(
                                        f"Jet-like global variable '{var_name}' with n_var='{n_var}' "
                                        f"(non-padded 2D / jagged path) has not been tested. "
                                        f"Please verify correctness before using this code path."
                                    )
                                    jet_n = np.array(payload[n_var])
                                    jagged = unflatten_to_jagged(arr_jlg, jet_n)
                                    n_jets = int(ak.max(jet_n))
                                    for idx in range(n_jets):
                                        per_jet = ak.pad_none(jagged, idx + 1, axis=1)[
                                            :, idx
                                        ]
                                        per_jet = ak.fill_none(
                                            per_jet, COFFEA_PADDING_VALUE
                                        )
                                        per_jet = ak.where(
                                            per_jet == COFFEA_PADDING_VALUE,
                                            H5_PADDING_VALUE,
                                            per_jet,
                                        )
                                        out_coll = f"{saved_var_base}_{idx}"
                                        print(
                                            f"Processing jet-like global {var_name}[{idx}] -> [{out_coll}, {var}]"
                                        )
                                        per_jet = cast_floats32(per_jet)
                                        update_global_mask(
                                            global_masks, out_coll, per_jet
                                        )
                                        write_block_split(
                                            tr_in,
                                            te_in,
                                            [out_coll, var],
                                            per_jet,
                                            train_mask,
                                            test_mask,
                                            shuffle,
                                        )

                    # Get the various k-values for each dataset
                    if "GluGlu" in dataset:
                        kl_val = extract_param_value(dataset, "kl")
                        kl_val_array = cast_floats32(
                            kl_val * ak.ones_like(payload[weight_name])
                        )
                        update_global_mask(global_masks, "Event", kl_val_array)
                        write_block_split(
                            tr_in,
                            te_in,
                            ["Event", "kl"],
                            kl_val_array,
                            train_mask,
                            test_mask,
                            shuffle,
                        )
                    elif "VBF" in dataset:
                        # Get the C2V and not the k_lambda because the c2v is unique for each dataset of vbf
                        # while the k_lambda is not
                        c2v_val = extract_param_value(dataset, "C2V")
                        c2v_val_array = cast_floats32(
                            c2v_val * ak.ones_like(payload[weight_name])
                        )
                        update_global_mask(global_masks, "Event", c2v_val_array)
                        write_block_split(
                            tr_in,
                            te_in,
                            ["Event", "kl"],
                            c2v_val_array,
                            train_mask,
                            test_mask,
                            shuffle,
                        )
                    else:
                        kl_padding = cast_floats32(
                            H5_PADDING_VALUE * ak.ones_like(payload[weight_name])
                        )
                        update_global_mask(global_masks, "Event", kl_padding)
                        write_block_split(
                            tr_in,
                            te_in,
                            ["Event", "kl"],
                            kl_padding,
                            train_mask,
                            test_mask,
                            shuffle,
                        )

                    # One MASK per global collection, written after all of its
                    # variables so that it covers every one of them
                    if args.global_mask:
                        for glob_coll, glob_mask in global_masks.items():
                            print(
                                f"Writing global mask [{glob_coll}, MASK]: "
                                f"{int(np.sum(~glob_mask))}/{N} events masked"
                            )
                            write_block_split(
                                tr_in,
                                te_in,
                                [glob_coll, "MASK"],
                                glob_mask,
                                train_mask,
                                test_mask,
                                shuffle,
                            )

        print(f"Wrote: {h5_tr}, {h5_te}")

    if regroup:
        missing = sorted(set(regroup) - regrouped_found)
        print(
            f"\nGlobal regroup '{global_regroup}': moved {len(regrouped_found)} "
            f"variable(s); not saved as global variables in this file, so not moved: "
            f"{missing or 'none'}"
        )


def print_event_counts():
    """Print the number of train/test/total events per dataset and in the final files."""
    for group, counts in _event_counts.items():
        width = max([len("TOTAL")] + [len(d) for d in counts])
        print("\n" + "=" * 80)
        print(f"EVENT COUNTS for jet collection group: {group}")
        print("=" * 80)
        print(f"{'dataset':<{width}}  {'train':>12}  {'test':>12}  {'total':>12}")
        tot_tr, tot_te = 0, 0
        for dataset, (n_tr, n_te) in sorted(counts.items()):
            print(f"{dataset:<{width}}  {n_tr:>12}  {n_te:>12}  {n_tr + n_te:>12}")
            tot_tr += n_tr
            tot_te += n_te
        print("-" * (width + 42))
        print(f"{'TOTAL':<{width}}  {tot_tr:>12}  {tot_te:>12}  {tot_tr + tot_te:>12}")


if __name__ == "__main__":

    coffea_to_h5(
        coffea_path=args.input,
        h5_path=args.output,
        regions=args.regions,
        class_labels=args.class_labels,
        jet_collections=args.jets,
        global_variables=args.global_vars,
        jet_like_global_variables=args.jet_like_global_vars,
        max_jets=args.max_jets,
        train_frac=args.train_frac,
        do_data_shuffling=not args.no_shuffle,
        global_regroup=args.global_regroup,
    )

    print_event_counts()

    if _pt_flatten_mixing_warned:
        print("\n" + "!" * 80)
        print(
            "!!! WARNING: Mixing pt-flatten and non-pt-flatten collections detected !!!"
        )
        print(
            "!!! Maybe need to change the global variable configuration,            !!!"
        )
        print(
            "!!! maybe you just need to reorder the global variables.               !!!"
        )
        print("!" * 80 + "\n")
