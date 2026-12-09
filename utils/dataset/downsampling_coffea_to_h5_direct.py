"""Downsampling of whole classes for coffea_to_h5_direct.py.

A class is downsampled either to a percentage of its events or to a total
number of events.  When the class is made of several datasets, the events to
keep are split among them proportionally to the number of events each dataset
has (after the high-weight / negative-weight filters, i.e. the events that
would be written anyway), and are then chosen at random inside every dataset.
Every event of the class therefore has the same probability to be kept, so the
distributions of the class are not biased by the downsampling: the relative
contribution of the datasets stays the one of the full class.
"""

import numpy as np
import pyarrow

from weights_handling_coffea_to_h5_direct import compute_written_mask


def parse_downsample(items, class_labels, error_fn):
    """Parse the ``--downsample`` values ``<class label>:<value>``.

    ``<value>`` is either a percentage of the events of the class to keep
    (e.g. ``10%`` or ``2.5%``) or the total number of events to keep for the
    class (e.g. ``100000``).

    Returns
    -------
    dict[class_idx] -> ("percent", float) or ("events", int)
    """
    downsample = {}
    for item in items:
        label, _, value = item.partition(":")
        if label not in class_labels or not value:
            error_fn(
                f"--downsample: '{item}' is not <class label>:<percentage>% or "
                f"<class label>:<number of events>, with one of the class labels "
                f"{class_labels}"
            )
        class_idx = class_labels.index(label)
        if class_idx in downsample:
            error_fn(f"--downsample: class '{label}' given more than once")

        value = value.strip()
        try:
            if value.endswith("%"):
                percent = float(value[:-1])
                if not 0 < percent <= 100:
                    raise ValueError
                downsample[class_idx] = ("percent", percent)
            else:
                n_events = int(value)
                if n_events <= 0:
                    raise ValueError
                downsample[class_idx] = ("events", n_events)
        except ValueError:
            error_fn(
                f"--downsample: invalid value '{value}' for class '{label}': use a "
                "percentage in (0, 100] followed by '%' (e.g. '10%') or a positive "
                "integer number of events (e.g. '100000')"
            )
    return downsample


def allocate_proportional(counts, target):
    """Split ``target`` events among datasets proportionally to ``counts``.

    Largest remainder method: the result sums exactly to ``target`` (which has
    to be <= sum(counts)) and no dataset gets more events than it has.
    """
    counts = np.asarray(counts, dtype=np.int64)
    total = int(counts.sum())
    if total == 0 or target <= 0:
        return np.zeros(len(counts), dtype=np.int64)
    if target >= total:
        return counts.copy()

    quotas = counts * (target / total)
    alloc = np.floor(quotas).astype(np.int64)
    remainder = int(target - alloc.sum())
    if remainder > 0:
        # stable sort so that ties are broken by the dataset order
        order = np.argsort(-(quotas - alloc), kind="stable")
        alloc[order[:remainder]] += 1
    return np.minimum(alloc, counts)


def load_weights(payload, weight_column):
    if type(payload) == pyarrow._dataset.FileSystemDataset:
        return np.array(payload.to_table(columns=[weight_column])[weight_column])
    return np.asarray(payload[weight_column].value)


def compute_downsample_masks(
    cols,
    regions,
    class_labels,
    weight_name,
    downsample,
    args,
    dataset_to_class_index_fn,
    seed,
):
    """Choose the events to keep for every dataset of the downsampled classes.

    Returns
    -------
    dict[(skey, dataset)] -> (keep_mask, n_eligible, n_keep)
        keep_mask : (N,) bool, True for the events kept
        n_eligible : number of events of the dataset that would be written
            without downsampling
        n_keep : number of events kept
    """
    if not downsample:
        return {}

    # {class_idx: [(skey, dataset, eligible mask), ...]}
    samples = {class_idx: [] for class_idx in downsample}
    for skey in cols:
        class_idx = dataset_to_class_index_fn(skey, class_labels)
        if class_idx not in downsample:
            continue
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
                payload = cols[skey][dataset][region]["nominal"]

            w = load_weights(payload, weight_column)
            samples[class_idx].append(
                (skey, dataset, compute_written_mask(w, region, args))
            )

    rng = np.random.default_rng(seed)
    masks = {}
    print()
    print("-" * 80)
    print("Downsampling classes")
    for class_idx, (mode, value) in sorted(downsample.items()):
        label = class_labels[class_idx]
        class_samples = sorted(samples[class_idx], key=lambda s: (s[0], s[1]))
        if not class_samples:
            raise ValueError(
                f"--downsample: no dataset found for class '{label}' (class {class_idx})"
            )

        counts = [int(np.sum(eligible)) for _, _, eligible in class_samples]
        total = sum(counts)
        if mode == "percent":
            target = int(round(total * value / 100.0))
            what = f"{value}% of the events"
        else:
            target = value
            what = f"{value} events"
            if target > total:
                print(
                    f"WARNING: class '{label}' has only {total} events, fewer than the "
                    f"{target} requested with --downsample: keeping all of them"
                )
        target = min(target, total)
        alloc = allocate_proportional(counts, target)

        print(
            f"Class {class_idx} ({label}): keeping {what} -> {int(alloc.sum())}/{total} "
            f"events ({100.0 * alloc.sum() / max(total, 1):.4f}%), split among "
            f"{len(class_samples)} dataset(s) proportionally to their size:"
        )
        for (skey, dataset, eligible), n_elig, n_keep in zip(
            class_samples, counts, alloc
        ):
            idx = np.flatnonzero(eligible)
            chosen = rng.choice(idx, size=int(n_keep), replace=False)
            keep_mask = np.zeros(len(eligible), dtype=bool)
            keep_mask[chosen] = True
            masks[(skey, dataset)] = (keep_mask, n_elig, int(n_keep))
            print(
                f"    {dataset}: {n_keep}/{n_elig} events "
                f"({100.0 * n_keep / max(n_elig, 1):.4f}%)"
            )

    return masks
