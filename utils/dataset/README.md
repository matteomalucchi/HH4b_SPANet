# coffea_to_h5_direct.py

> The conversion, the transfer to the training machine and everything after it
> are automated by the law tasks: `law run hh4b.Dataset --dataset-config
> <coffea dir>/dataset.yaml` runs exactly the command described here, with the
> arguments taken from a YAML file next to the coffea one.  See
> [`law_tasks/README.md`](../../law_tasks/README.md).

Converts `.coffea` accumulator files directly to HDF5 files in the SPANet input format, without an intermediate Parquet step.

## Basic usage

```bash
python utils/dataset/coffea_to_h5_direct.py \
    -i input.coffea \
    -o path/to/output/prefix_name
```

The script writes one pair of files per jet collection group:

```
path/to/output/prefix_name<JetCollectionName>_train.h5
path/to/output/prefix_name<JetCollectionName>_test.h5
```

**Data datasets and MC-only columns.** The pt-flattened collections and
`random_pt_weights` are not saved for data (dataset key containing `DATA`).
If any data dataset is in the input, the columns matching
`MC_ONLY_COLUMN_PATTERNS` (`PtFlatten`, `random_pt_weights`, defined at the
top of `coffea_to_h5_direct.py`) are dropped for **every** dataset, so that
all the h5 columns have the same length, and the jet collection groups
containing a pt-flattened collection are skipped with a warning.
The columns that only exist for data (`DATA_ONLY_COLUMN_PATTERNS`, the
`morphing_weight` ones) are not saved as inputs when there is MC as well; they
can still be used as weight with `--weight-columns`.

At the end, for each jet collection group, a table is printed with the number of train, test and total (train+test) events written for each dataset, plus a `TOTAL` row with the number of events in the final train and test files combining all datasets. Events removed by the high-weight filter are not counted.

## All CLI options

| Flag | Default | Description |
|------|---------|-------------|
| `-i`, `--input` | *(required)* | Input `.coffea` file path |
| `-o`, `--output` | *(required)* | Output HDF5 path prefix (e.g. `path/to/file/prefix_`) |
| `-r`, `--regions` | `2b_signal_region_postW 4b_signal_region` | Regions to use, one per class label (positional correspondence) |
| `-cl`, `--class-labels` | `DATA GluGlu` | Class labels for classification, one per region. A dataset belongs to the first label contained in its name (case-insensitive); a label with `*` is a pattern, `*` standing for any characters, e.g. `GluGlu*2024` (only the 2024 GluGlu datasets) or `DATA*2024*EraI`. When reading from parquet, only the datasets matching one of the class labels are loaded. If passed with no values (`-cl`), all datasets are saved without the `CLASSIFICATIONS` group and exactly one region must be given with `-r` (error otherwise) |
| `-j`, `--jets` | `JetTotalSPANetPtFlattenPadded JetTotalSPANetPadded` | Jet collections to process (see [Collection configuration](#collection-configuration)) |
| `-g`, `--global-vars` | `all` | Global (event-level) variables to save, or `all` (see [Global variables](#global-variables)) |
| `-jg`, `--jet-like-global-vars` | *(none)* | Jet-like collections unpacked into 1-D global variables (`Jet_1`, `Jet_2`, …), or the name of a `jet_like_global_collections_dict` group |
| `-m`, `--max-jets` | `5 5` | Maximum number of jets to keep, one value per jet collection |
| `-rs`, `--resonances` | `DEFAULT_RESONANCES` | Set the `TARGETS` are written with, i.e. how the daughters are named: `h2: b1, b2` with `DEFAULT_RESONANCES`, `h2: b3, b4` with `OLD_RESONANCES`.  It has to match the `EVENT` section of the event file the model is trained with (see [Resonances](#resonances)) |
| `-rd`, `--resonance-list` | `h1 h2 vbf add` | Which resonances are written, out of the chosen set |
| `-gr`, `--global-regroup` | *(none)* | Name of a `global_regroup_dict` group: the global variables it lists are moved to a group of their own, on top of how they are saved otherwise (see [Moving global variables to a group of their own](#moving-global-variables-to-a-group-of-their-own)). Set `global_regroup: <NAME>` in the dataset YAML of the law tasks |
| `-gm`, `--global-mask` | off | Write `INPUTS/<collection>/MASK` for every global collection, jet-like ones (`Jet_1`, …) and `Event` (with `kl`) included. An event is `False` for a collection when **all** its variables are the pad value, so SPANet drops that global vector in that event instead of reading the pad value as a real input. Without it SPANet treats every global vector as real. The same mask has to be fed to the `<collection>_mask` input of the exported ONNX model. Set `global_mask: true` in the dataset YAML of the law tasks |
| `-tf`, `--train-frac` | `0.8` | Fraction of events used for training |
| `-ns`, `--no-shuffle` | off | Disable random shuffling of events |
| `--novars` | off | Expect the old save format without variations (no `nominal` key) |
| `-ds`, `--downsample` | *(none)* | `<class label>:<value>` pairs downsampling a class, see [Downsampling a class](#downsampling-a-class) |
| `--downsample-keep-weights` | off | With `--downsample`, do not scale up the weights of the kept events |
| `--downscale_training` | off | Downscale the training fraction of the background by 33398/1629245 (mixed vs. 2b). Ignored when no class labels are given |

Weights are written **as they come out of coffea** unless one of these is
given:

| Flag | Default | Description |
|------|---------|-------------|
| `-n`, `--norm-weights` | off | Divide the weights by `sum_genweights`.  Mutually exclusive with `--balance-weights` |
| `-bw`, `--balance-weights` | `none` | Rescale by a target computed from `sum(\|weight\|)` instead: `class` gives every class the same total, `sample` balances every dataset on its own |
| `--balance-sample-scope` | `global` | Only with `--balance-weights=sample`: `global` normalizes every sample independently, `within-class` additionally forces the total of each class to be equal |
| `-wc`, `--weight-columns` | *(none)* | `<class label>:<column>` pairs: the column written as `WEIGHTS/weight` for that class, instead of `weight`, e.g. `DATA:events_morphing_weight`. With `--balance-weights` the datasets of such a class are normalized together, so that the relative weights of its events are kept |
| `-nwt`, `--neg-weight-treatment` | `none` | What to do with negative weights: `none`, `zero` or `abs` |
| `-rw`, `--remove-high-weights` | off | Drop events whose weight is very high, in the regions whose name contains `post` |
| `-acwf`, `--all-cat-weight-filter` | off | The same, in every category |
| `--weight-threshold` | *(dynamic)* | Fixed absolute threshold for the two filters above |
| `--weight-threshold-factor` | `10.0` | Factor on `median(\|w\|)` used as the dynamic threshold; ignored with `--weight-threshold` |

## Downsampling a class

`-ds <class label>:<value>` keeps only part of the events of a class, given
either as a percentage or as a total number of events:

```bash
-ds DATA:10%          # keep 10% of the DATA events
-ds DATA:500000       # keep 500000 DATA events in total (train + test)
-ds DATA:10% GluGlu:200000   # several classes at once
```

When the class is made of several datasets, the events kept are split among
them **proportionally to the number of events of each dataset** (largest
remainder, so the total is exactly the one asked), and are then chosen at
random inside every dataset.  Every event of the class has the same
probability to be kept, so the relative contribution of the datasets, and
hence the distributions of the class, are not biased.

- The counts are the events that would be written anyway, i.e. after the
  high-weight filter (`-rw`/`-acwf`, and `-nwt zero` together with it).
- The same events are kept for every jet collection group (fixed seed), and
  the train/test split is then done on them as usual (`--train-frac`).
- The weights of the kept events are multiplied by
  `(events before) / (events kept)` of their dataset, so that the sum of
  weights of every dataset (and class) is unchanged; `--downsample-keep-weights`
  disables this.
- Asking for more events than the class has keeps all of them, with a warning.

With the law tasks, set it in the dataset YAML (or with `--downsample` on the
command line of `law run hh4b.Dataset`):

```yaml
downsample:
  DATA: 10%
  GluGlu: 200000
# downsample_keep_weights: true
```

or as a list, `downsample: [DATA:10%, GluGlu:200000]`.

## Resonances

The `TARGETS` of the h5 are named after the daughters of each resonance, and
`-rs` picks the set:

| set | `h1` | `h2` | `vbf` |
|---|---|---|---|
| `DEFAULT_RESONANCES` (default) | `b1`, `b2` | `b1`, `b2` | `q1`, `q2` |
| `OLD_RESONANCES` | `b1`, `b2` | `b3`, `b4` | `q1`, `q2` |

It has to be the set of the `EVENT` section of the event file the model is
trained with, since those are the names SPANet looks for.  The `add`
resonance (`a1`) is written with either of them, and `-rd` selects which
resonances are written at all.  A new set is added to `RESONANCES_DICT` at the
top of `coffea_to_h5_direct.py`.

## Collection configuration

Collection configuration is defined in `collections_coffea_to_h5_direct.py`.
The file exports three objects used by the main script:

- `KEEP_TOGETHER_COLLECTIONS` — prefixes that should not be split on the first underscore when inferring the collection name from a variable name.
- `jet_collections_dict` — named groups of jet collections (see below).
- `global_collections_dict` — named groups of global variables (see below).

### Easy mode: plain collection names

For the simplest case, pass one or more coffea collection names directly:

```bash
python utils/dataset/coffea_to_h5_direct.py \
    -i input.coffea -o out/prefix_ \
    -j JetTotalSPANetPtFlattenPadded JetTotalSPANetPadded \
    -m 5 5
```

Each name is treated as a single-collection group saved under the HDF5 key `Jet` with up to `--max-jets` jets, no resonance targets.

### Advanced mode: predefined uppercase group keys

Pass a single **uppercase** key (e.g. `JET_COLLECTIONS_SEPARATE_HIGGS_VBF`) as the `-j` argument. The script looks it up in `jet_collections_dict` and replaces it with the full list of collection groups defined there.

```bash
python utils/dataset/coffea_to_h5_direct.py \
    -i input.coffea -o out/prefix_ \
    -j JET_COLLECTIONS_SEPARATE_HIGGS_VBF \
    -g GLOBAL_COLLECTIONS_VBF
```

### Jet collection group format

Each entry in `jet_collections_dict` is a **list of groups**. A group is a dictionary mapping coffea collection names to their configuration:

```python
jet_collections_dict = {
    "MY_GROUP_KEY": [          # one entry per output file pair
        {
            "CoffeaCollectionName": {
                "saved_name": "HDF5GroupName",   # name in INPUTS/<saved_name>/
                "max_num_jets": 4,               # pad/clip to this many jets
                "resonances": ["h1", "h2"],      # None → dummy targets; list → real targets
                # "min_num_jets": 4,             # optional, default 4
            },
            # optionally a second collection in the same output file:
            "AnotherCoffeaCollection": {
                "saved_name": "JetVBF",
                "max_num_jets": 5,
                "resonances": ["vbf"],
            },
        },
        # additional groups → additional output file pairs
    ],
}
```

Resonance labels must be a subset of `h1`, `h2`, `vbf` (matching the provenance encoding 1, 2, 3 in the coffea file). Set `resonances: None` to write dummy integer targets instead.

### Global variables

By default (`-g all`) every variable whose collection has no corresponding `_N` count column is treated as a global (event-level) variable and stored under `INPUTS/<Collection>/<var>`.

To select specific variables explicitly, pass their coffea names:

```bash
-g events_mjjJetTotalSPANetPtFlattenPadded events_detaJetTotalSPANetPtFlattenPadded
```

To use a predefined uppercase group key from `global_collections_dict`, pass it as the sole `-g` argument:

```bash
-g GLOBAL_COLLECTIONS_VBF
```

#### Global collection group format

Each entry in `global_collections_dict` is a **list of dictionaries**, one per jet collection group (same length and order as the corresponding jet group list). Each dictionary maps coffea variable names to their HDF5 destination:

```python
global_collections_dict = {
    "MY_GLOBAL_KEY": [
        {   # corresponds to jet group index 0
            "events_mjjJetColl": {
                "saved_name_coll": "Event",   # INPUTS/<saved_name_coll>/
                "saved_name_var": "mjjVBF",   # INPUTS/Event/mjjVBF
            },
            # more variables ...
        },
        {   # corresponds to jet group index 1
            # ...
        },
    ],
}
```

#### Moving global variables to a group of their own

`--global-mask` writes one `MASK` per global group, and masks a group in an
event only when **all** its variables are padded.  A variable that is padded
while the others of its group are not, e.g. `mjj` of the VBF pair in `Event`
next to `HT`, is never masked: its pad value goes into the network.  Such
variables have to be in a group of their own.

`global_regroup_dict` lists these special cases, by name, each mapping a coffea
column to the group (and optionally the name) it is saved with.  It is applied
on top of `-g all` or of a `global_collections_dict` group, so it works with
either:

```python
global_regroup_dict = {
    "VBF_PAIR_GLOBAL": {
        "events_mjjJetGoodVBFMergedProvVBFPadded": {
            "saved_name_coll": "VBFPair",   # INPUTS/VBFPair/
            "saved_name_var": None,         # keep the name: INPUTS/VBFPair/mjjJetGoodVBFMergedProvVBFPadded
        },
        # more variables ...
    },
}
```

```bash
-gr VBF_PAIR_GLOBAL --global-mask
```

The columns of a group that are not in the coffea file are skipped (the
converter prints which ones), so the variants of a variable, e.g. the
`PtFlatten` ones, can be listed together.  The event file has to list the
moved variables under their new group, e.g.
`event_files/HH4b/vbf_ggf/hh4b_vbf_ggf_pairing_classification_vbfpairing_JetVBF_DNNVars_JetHiggsGlobal_btag_VBFPairGlobal.yaml`.
Two columns saved under the same `[group, variable]` stop the conversion.

### `KEEP_TOGETHER_COLLECTIONS`

When inferring `(collection, variable)` from a coffea column name, the script splits on the first underscore. Prefixes listed in `KEEP_TOGETHER_COLLECTIONS` are exempt and treated as the full collection name:

```python
KEEP_TOGETHER_COLLECTIONS = ["add_jet1pt"]
# "add_jet1pt_pt" → collection="add_jet1pt", var="pt"  (not collection="add", var="jet1pt_pt")
```

## Output HDF5 structure

```
train.h5 / test.h5
├── INPUTS/
│   ├── <saved_name>/       # one group per jet collection
│   │   ├── pt
│   │   ├── eta
│   │   ├── ...
│   │   └── MASK
│   └── Event/              # global variables
│       ├── kl
│       └── ...
├── TARGETS/                # the daughters follow -rs, see Resonances
│   ├── h1/  b1, b2
│   ├── h2/  b1, b2         # b3, b4 with OLD_RESONANCES
│   └── vbf/ q1, q2
├── WEIGHTS/
│   └── weight
└── CLASSIFICATIONS/        # only written if class labels are given
    └── EVENT/
        └── class
```

## Examples

### Simple: two plain collections, one region pair

```bash
python utils/dataset/coffea_to_h5_direct.py \
    -i ./output_all.coffea \
    -o ./h5/spanet_ \
    -r 2b_signal_region_postW 4b_signal_region \
    -cl DATA GluGlu \
    -j JetTotalSPANetPtFlattenPadded JetTotalSPANetPadded \
    -m 5 5 \
    --norm-weights
```

### Advanced: separate Higgs and VBF jet collections with VBF global variables

```bash
python utils/dataset/coffea_to_h5_direct.py \
    -i ./output_all.coffea \
    -o ./h5/spanet_ \
    -r 2b_signal_region_postW 4b_signal_region \
    -cl DATA GluGlu \
    -j JET_COLLECTIONS_SEPARATE_HIGGS_VBF \
    -g GLOBAL_COLLECTIONS_VBF
```

# plot_h5_inputs_per_kl.py

Plots every input variable of a SPANet h5 file (everything under `INPUTS/`)
separately for each sample, identified by the event variable `INPUTS/Event/kl`
(for the VBF samples this field holds C2V), with one plot per class
(`CLASSIFICATIONS/EVENT/class`, by default `0:ggF 1:VBF`). The plots are made
with `HEPPlotter`. Histograms are normalized to unit area to compare the shapes,
and under/overflows are added to the first/last bin. Sequential inputs (e.g.
`JetVBF/pt`) give one plot per object index, and padded entries are removed with
the `MASK` of the collection. Entries equal to the padding values of the h5
conversion (`9999`, `-999`) are dropped for all the variables. A table with the
number of events and the sum of weights per class and kl is printed at the start.

```bash
python3 utils/dataset/plot_h5_inputs_per_kl.py -i <file.h5> -o <output_dir> \
    [--class-names 0:ggF 1:VBF] [--param-names 0:kl 1:C2V] [--weighted] \
    [--vars <regex> ...] [--skip <regex> ...] [--padding-values 9999 -999] \
    [--max-objects N] [--flatten-sequential] [--max-events N] [--bins 50] [--log] [--pdf] [-j N]
```

The histograms are filled in the main process while a pool of `-j` processes
draws the plots (by default one per CPU).

| Flag | Default | Description |
|------|---------|-------------|
| `-i`, `--input` | *(required)* | Input SPANet h5 file |
| `-o`, `--output-dir` | *(required)* | Output directory, plots saved as `<class>/<group>/<variable>[_<index>].png` |
| `--class-names` | `0:ggF 1:VBF` | Mapping class index → name |
| `--param-names` | `0:kl 1:C2V` | Mapping class index → name of the coupling stored in `INPUTS/Event/kl`, used in the legend |
| `--weighted` | off | Fill the histograms with `WEIGHTS/weight` |
| `--vars` | all | Only plot variables whose `<group>/<name>` matches one of these regexes |
| `--skip` | `MASK`, `kl`, `event`, `era`, `year` | Regexes of variables to skip |
| `--padding-values` | `9999 -999` | Values treated as padding and dropped |
| `--max-objects` | all | Maximum number of objects plotted per sequential collection |
| `--flatten-sequential` | off | One histogram with all the objects of a sequential collection |
| `--max-events` | all | Read only the first N events |
| `--bins` | `50` | Number of bins |
| `--log` | off | Logarithmic y axis |
| `--pdf` | off | Also save pdf files |
| `-j`, `--workers` | `0` (all CPUs) | Number of processes drawing the plots |
