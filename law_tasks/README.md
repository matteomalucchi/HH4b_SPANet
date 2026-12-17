# law pipeline: from the coffea files to the performance plots

[law](https://github.com/riga/law) tasks that chain the whole workflow of a
SPANet model: **convert** the coffea outputs into h5 inputs and **transfer**
them to the training machine, submit (or reuse) the **training**, compute the
**predictions**, plot the **training metrics**, register the model in the
performance configurations, produce the **efficiency** and **ROC** plots, and
**export** the trained model to ONNX and copy it back to the machine the
analysis runs on.

The chain spans two machines, as it does by hand: the conversion runs where
the coffea files are, everything else runs on lxplus.  The ONNX model travels
the way the inputs came, backwards.

```
analysis machine                     lxplus
----------------                     ------
hh4b.Dataset  --- rsync to EOS --->  hh4b.Performance
              <-- the ONNX model ---
```

Every task knows its outputs, so nothing is computed twice: rerunning the
pipeline after a crash, or for a model that is already trained, only executes
what is missing.

## Setup

On **lxplus**, all commands run inside the SPANet virtual environment (e.g.
`spanet_env_test_eos`), *outside* the apptainer container: the tasks enter the
container themselves whenever a payload needs it.

```bash
# once, e.g. in the .bashrc
export SPANET_MAIN_DIR="/afs/cern.ch/user/${USER:0:1}/${USER}"                       # SPANet + HH4b_SPANet checkouts
export SPANET_ENV_DIR="/eos/user/${USER:0:1}/${USER}/spanet_infos/spanet_env_test_eos"  # virtual environment
export SPANET_OUT_DIR="/eos/user/${USER:0:1}/${USER}/php-plots/SPANet_studies/training_outputs"  # where the trainings go
export SPANET_EFF_BASE_CONFIG="utils/performance/efficiency_configuration_vbf_ggf.py"  # the efficiency configuration to extend
export spanet_roc_base_config="utils/roccurves/roc_configuration_vbf_ggf.py"         # the ROC configuration to extend

# in every session, from the repository root
cd $SPANET_MAIN_DIR/HH4b_SPANet
source setup_law.sh
```

`$SPANET_EFF_BASE_CONFIG` and `$SPANET_ROC_BASE_CONFIG` are the settings with
no default: they name the efficiency and ROC configurations the generated ones
extend, i.e. which models a new one is drawn next to.  `eff_base_config` and
`roc_base_config` in `law.cfg` do the same; without either, `hh4b.RegisterModel`
stops and says what to set.  A relative path is read from the repository.

`setup_law.sh` says so at the end of its output, so an unset one is seen right
away and not after a training.

`setup_law.sh` activates the environment, exports `LAW_CONFIG_FILE`, makes the
`law_tasks` package importable and builds the task index (needed for the shell
auto-completion).  `law` itself is part of `requirements.txt`; install it with
`pip install law` if the environment predates it.

On the **analysis machine** (the one with the coffea files) only the dataset
tasks run, in the environment that reads coffea. `SPANET_ENV_DIR` is not
needed there; `law` has to be installed in that environment:

```bash
export SPANET_COFFEA_BASE="/work/${USER}/out_hh4b"          # where the coffea outputs live
export SPANET_REMOTE_HOST="<cern user>@lxplus.cern.ch"      # default: $USER@lxplus.cern.ch
export SPANET_REMOTE_INPUT_DIR="/eos/user/x/xyz/spanet_infos/spanet_inputs"

cd HH4b_SPANet
source setup_law.sh
```

## Step 0: the inputs (on the analysis machine)

```bash
law run hh4b.Dataset --dataset-config <coffea dir>/dataset.yaml
```

replaces the manual

```bash
cd <coffea dir>
python utils/dataset/coffea_to_h5_direct.py --input output_all.coffea --output <prefix> \
    --regions <region> <region> --class-labels GluGlu VBF -j <jets> -jg <jet-like globals>
rsync <prefix>*<collection>_*.h5 <user>@lxplus.cern.ch:<eos input dir>/
```

| task | what it does |
|---|---|
| `hh4b.ConvertDataset` | runs `coffea_to_h5_direct.py`; its outputs are the h5 files, so a dataset that is already converted is not converted again |
| `hh4b.TransferDataset` | creates the destination directory and `rsync`s the h5 files to the training machine |
| `hh4b.Dataset` | wrapper, writes a summary with the `training_file` path to put into the options file |

### The configuration of a dataset

A dataset is described by a YAML file **next to the coffea file it converts**,
which is passed to the command:

```bash
cp $SPANET_MAIN_DIR/HH4b_SPANet/law_tasks/dataset_template.yaml \
   /work/me/out_hh4b/VBF/out_my_study/dataset.yaml
$EDITOR /work/me/out_hh4b/VBF/out_my_study/dataset.yaml

law run hh4b.Dataset --dataset-config /work/me/out_hh4b/VBF/out_my_study/dataset.yaml
```

```yaml
# /work/me/out_hh4b/VBF/out_my_study/dataset.yaml
output_prefix: FixMASK_AllKlambda_..._JetGoodProvHiggsPaddedGlobal_
regions: [hh4b_vbf_..._nokincut_region, hh4b_vbf_..._nokincut_region]
class_labels: [GluGlu, VBF]
jets: JET_COLLECTIONS_VBF_PAIRING_AFTER_HIGGS_PAIRING_TOTAL
jet_like_global_vars: JET_LIKE_GLOBAL_HIGGS_ORDERED
remote_dir: /eos/user/m/me/spanet_infos/spanet_inputs/vbf/out_..._vbfregions
```

The fields are at the top level, there is no name to invent and no path to
repeat: the dataset is named after the file -- after the *directory* when the
file is called `dataset.yaml` -- and `coffea_dir` is the directory the file
lives in.  The description stays with the samples it describes, so the next
person who opens that directory can see how its h5 files were made, and the
markers, the log and the journal of the conversion are written next to it.

Write the directories as full paths, the way you would type them to go and
look at the files: `coffea_dir`, `output_dir` and `remote_dir` are taken as
they are when they start with a `/`.  A relative one is still resolved against
`coffea_base` and `remote_input_base`, which is what the shared
`law_tasks/datasets.yaml` below does.

`law_tasks/dataset_template.yaml` is the file to copy: every field with what
happens without it.

Fields: `coffea_dir`, `coffea_file`, `output_dir` (default: the coffea
directory), `scratch_dir` (see below), `output_prefix`, `regions`, `class_labels`, `years` (only the datasets of these
years, e.g. `years: [2024]` for a coffea file holding several years), `jets`, `global_vars`,
`jet_like_global_vars`, `max_jets`, `resonances`, `global_regroup` (a
`global_regroup_dict` group moving single global variables to a group of their
own, see `--global-regroup` in `utils/dataset/README.md`), `global_mask` (`true` writes
a `MASK` for every global collection, see `--global-mask` in
`utils/dataset/README.md`), `downsample` (classes to downsample, e.g.
`downsample: {DATA: 10%, GluGlu: 200000}`, a percentage or a total number of
events per class, see [Downsampling a class](../utils/dataset/README.md#downsampling-a-class)),
`downsample_keep_weights` (`true` does not scale up the weights of the kept
events), `convert_args` (anything
else for the converter, e.g. the weight normalization, see below) and
`remote_dir`.

With `scratch_dir` (or `--scratch-dir`) the h5 files are written to
`<scratch_dir>/<dataset name>` first and copied to `output_dir` when the
conversion is finished. It is needed when `output_dir` is on `/pnfs`, where files
can not be modified: there the copy is done with `xrdcp`, which needs a valid grid
proxy. The journal and the markers are then written next to the coffea file, and
the scratch copy is not deleted.

```bash
law run hh4b.Dataset --dataset-config <coffea dir>/dataset.yaml \
    --output-dir /pnfs/psi.ch/cms/trivcat/store/user/$USER/<dir> --scratch-dir /scratch/$USER
```

### The central configuration

`law_tasks/datasets.yaml` (`dataset_config` in `law.cfg`) describes several
datasets at once, each selected by name, and keeps working:

```bash
law run hh4b.Dataset --dataset vbf_ggf_all_klambda_dnnvars_nokincut_higgsglobal
```

```yaml
defaults:                       # applied to every dataset
  coffea_file: output_all.coffea
  class_labels: [GluGlu, VBF]
  jets: JET_COLLECTIONS_VBF_PAIRING_AFTER_HIGGS_PAIRING_TOTAL
  jet_like_global_vars: JET_LIKE_GLOBAL_HIGGS_ORDERED

datasets:
  vbf_ggf_all_klambda_dnnvars_nokincut_higgsglobal:
    coffea_dir: VBF/out_ggf_vbf_spanet_input_..._vbfregions   # relative to coffea_base
    output_prefix: FixMASK_AllKlambda_..._JetGoodProvHiggsPaddedGlobal_
    regions: [hh4b_vbf_..._nokincut_region, hh4b_vbf_..._nokincut_region]
    remote_dir: vbf/out_ggf_vbf_spanet_input_..._vbfregions   # relative to remote_input_base
```

Its paths stay **relative**, because that file is shared through the
repository and `/work/<me>/out_hh4b` is not where the coffea files of the next
person are: `coffea_dir` is resolved against `coffea_base` and `remote_dir`
against `remote_input_base`, so the same entry works for everybody.  A file
written next to its coffea one lives in your own area and says the paths in
full instead.

| | next to the coffea file | `law_tasks/datasets.yaml` |
|---|---|---|
| selected by | `--dataset-config <path>` | `--dataset <name>` |
| shape | the fields at the top level | `defaults:` and a `datasets:` mapping |
| `coffea_dir` | the directory of the file, or a full path | relative to `coffea_base` |
| `remote_dir` | a full path | relative to `remote_input_base` |
| lives | with the samples it describes | in the repository, shared |

Both read the same fields and `--dataset-config` reads either shape -- they
are told apart by the `datasets:` mapping -- and an absolute path is taken as
it is in both, so a central entry *can* hold one; it is only of no use to
anybody else.

### The collection groups

`jets`, `global_vars` and `jet_like_global_vars` are the `-j`, `-g` and `-jg`
arguments of the converter: either the collections and variables themselves,
or the name of a group defined in
`utils/dataset/collections_coffea_to_h5_direct.py`.

| field | dictionary of the module | example |
|---|---|---|
| `jets` | `jet_collections_dict` | `JET_COLLECTIONS_VBF_PAIRING_AFTER_HIGGS_PAIRING_TOTAL` |
| `global_vars` | `global_collections_dict` | `GLOBAL_COLLECTIONS_VBF` |
| `jet_like_global_vars` | `jet_like_global_collections_dict` | `JET_LIKE_GLOBAL_HIGGS_ORDERED` |

```yaml
datasets:
  my_study:
    jets: JET_COLLECTIONS_SEPARATE_HIGGS_VBF      # three jet collection groups
    global_vars: GLOBAL_COLLECTIONS_SEPARATE_HIGGS_VBF   # three entries as well
    jet_like_global_vars: JET_LIKE_GLOBAL_HIGGS_ORDERED
```

Without `global_vars` the converter keeps its default, `all`, which saves
every non-jet variable as a global one.  A `GLOBAL_COLLECTIONS_*` group saves
the variables it lists instead, under the names it gives them -- and it holds
one entry **per jet collection group**, because the converter takes the global
variables of the *n*-th jet collection group from its *n*-th entry.  A group
with fewer entries than `jets` has would fail in the middle of the conversion,
so `hh4b.ConvertDataset` stops before loading the coffea file:

```
the global variable group 'GLOBAL_COLLECTIONS_VBF' describes 2 jet collection
group(s) while 'JET_COLLECTIONS_SEPARATE_HIGGS_VBF' has 3; every jet collection
group needs its own entry in global_collections_dict
```

A name that is in none of those dictionaries is a typo, and is reported with
the groups the module does hold, instead of being passed on as a literal
collection name and producing files nobody asked for.

### The resonances

`resonances` picks the set the `TARGETS` are written with, i.e. how the
daughters of each resonance are named in the h5 -- the `-rs` argument of the
converter:

| set | `h1` | `h2` | `vbf` |
|---|---|---|---|
| `DEFAULT_RESONANCES` (default) | `b1`, `b2` | `b1`, `b2` | `q1`, `q2` |
| `OLD_RESONANCES` | `b1`, `b2` | `b3`, `b4` | `q1`, `q2` |

```yaml
datasets:
  my_study:
    resonances: OLD_RESONANCES
```

It has to be the set of the `EVENT` section of the event file the model is
trained with, since those are the names SPANet looks for:

```yaml
EVENT:
  h1:
    - b1: JetHiggs
    - b2: JetHiggs
  h2:
    - b3: JetHiggs    # b1 with DEFAULT_RESONANCES, b3 with OLD_RESONANCES
    - b4: JetHiggs    # b2                          b4
```

The same names come back at the other end of the pipeline: the efficiency
script pairs the jets with one of the two, and `hh4b.RegisterModel` reads
which one from that `EVENT` section (see [The jets and the
resonances](#the-jets-and-the-resonances-from-the-event-file)).  `--resonances
OLD_RESONANCES` forces it for a file whose event file does not say it, on
`hh4b.RegisterModel` or, in a whole run, as
`--hh4b.RegisterModel-resonances OLD_RESONANCES`.

New sets are added to `RESONANCES_DICT` in
`utils/dataset/coffea_to_h5_direct.py` (the conversion) and to the one of
`utils/performance/efficiency_functions.py` (the efficiencies); the converter
lists the ones it knows in `--help` and rejects anything else.

Every one of them is also a command line option, so a dataset needs no file
at all:

```bash
law run hh4b.Dataset --dataset my_study \
    --coffea-dir VBF/out_my_study --output-prefix My_Study_ \
    --regions "my_region my_region" --remote-dir vbf/out_my_study
```

### Weights, and any other converter flag

`coffea_to_h5_direct.py` writes the coffea `weight` column into
`WEIGHTS/weight` **as it is**: it normalizes only when asked, so without a
flag the h5 carries whatever the coffea production put there, which can be
many orders of magnitude away from one.  The two flags that change this are

| flag | what it does |
|---|---|
| `-n` / `--norm-weights` | divides by `sum_genweights` of the dataset |
| `-bw class` / `-bw sample` | rescales so each class (or each sample) sums to 1 |

They are mutually exclusive.  Everything the converter accepts and the tasks
do not model themselves goes through `convert_args`, in the dataset entry:

```yaml
  vbf_ggf_all_klambda_dnnvars_nokincut_higgsglobal:
    ...
    convert_args: "-n"        # or: "-bw class", "-n -rw", ...
```

or on the command line, where the value **has to be attached with `=`** (or
start with a space), otherwise `-n` is read as a law option and not as its
value:

```bash
law run hh4b.Dataset --dataset <name> --convert-args="-n"
law run hh4b.Dataset --dataset <name> --convert-args="-n -m 5 5"   # several of them
```

Changing the flags does not change the file names, so the h5 files of an
earlier conversion are in the way: add `--overwrite` to replace them, on
`hh4b.Dataset` to redo the conversion *and* the copy to EOS, or on
`hh4b.ConvertDataset` to redo the conversion alone.

```bash
law run hh4b.Dataset --dataset <name> --convert-args="-n" --overwrite
```

Check what came out with

```python
import h5py, numpy as np
with h5py.File("<prefix><collection>_train.h5") as h:
    w = h["WEIGHTS/weight"][:]
    print(w.mean(), w.sum(), np.abs(w).max())
```

### Which files are produced

`coffea_to_h5_direct.py` writes one `<prefix><jet collection group>_train.h5`
and `_test.h5` pair per jet collection group, and a named group such as
`JET_COLLECTIONS_VBF_PAIRING_AFTER_HIGGS_PAIRING_TOTAL` expands to several
groups. The tasks expand the group the same way, which is how they know their
outputs up front.

On data -- a dataset whose `class_labels` hold `DATA` -- the converter skips
the groups with an MC-only collection (`PtFlatten`, `random_pt_weights`), so
the tasks drop those groups from their expected outputs as well and only the
remaining files are checked and transferred.

Everything in the output directory whose name starts with `output_prefix` is
then copied to the training machine -- the files of every group, and anything
else the conversion wrote under that prefix, whether or not its name was known
in advance. Two datasets sharing a directory therefore need prefixes that are
not a prefix of one another.

Once the transfer is done, the summary prints the `training_file` to put into
the options file, e.g.

```
training_file entries for the options file:
  "JetGoodVBFMergedProvVBFPadded_JetGoodProvHiggsPadded": "/eos/user/x/xyz/spanet_infos/spanet_inputs/vbf/out_..._vbfregions/FixMASK_..._train.h5"
```

From there on, everything runs on lxplus.

## The one command (on lxplus)

```bash
law run hh4b.Performance \
    --options-file options_files/HH4b/vbf_ggf/hh4b_pairing_vbf_ggf_all_Klambda_VBFPairing_JetHiggsGlobal_DNNVars_VBFNoKinCut_ClassLoss7.json \
    --seed 100
```

This is the equivalent of the manual chain

```bash
python3 jobs/submit_jobs_seed.py -c jobs/config/training_1gpu_1d.yaml -s 100:100 -o <options> -out $SPANET_OUT_DIR
# ... wait for the job, then, inside the container:
python -m spanet.predict ./ predict_<test>.h5 -tf <test file> --gpu
python scripts/plot_training_metrics.py -d <version dir>
# ... edit the two performance configurations by hand, then:
python3 utils/performance/efficiency_studies.py ...   # three times
python3 utils/roccurves/ROC_plots.py ...              # twice
# and, for the model the analysis reads:
python -m spanet.export ./ <onnx dir>/<model>.onnx --gpu
rsync <onnx dir>/<model>.onnx <me>@<analysis machine>:/work/<me>/spanet_vbf_models/
```

and does, in order:

| task | what it does |
|---|---|
| `hh4b.Training` | submits the training to HTCondor and waits for it, **or** adopts an already trained `version_N` |
| `hh4b.Predict` | `spanet.predict` on the test file derived from the training file |
| `hh4b.TrainingMetrics` | `scripts/plot_training_metrics.py` on the version directory |
| `hh4b.RegisterModel` | writes the efficiency/ROC configurations containing this model |
| `hh4b.EfficiencyPlots` | one `efficiency_studies.py` run per entry of `[efficiency_plots]` the event file of the model allows |
| `hh4b.RocPlots` | one `ROC_plots.py` run per entry of `[roc_plots]`, when the model classifies |
| `hh4b.ExportModel` | `spanet.export` on the training, writing `<run dir>/<model>.onnx` -- **last**, once everything above is there |
| `hh4b.TransferModel` | copies that file to the machine the analysis runs on, when one is configured |
| `hh4b.Performance` | wrapper, writes a summary with every produced path |

Useful law flags: `--print-status -1` (what is done and what is missing),
`--print-deps -1`, `--remove-output 0` (drop the outputs of a task and rerun
it), `--workers 4`, `--log-level DEBUG` (luigi's verbose output).

The tasks run without a central scheduler: `law.cfg` sets
`[luigi_core] local_scheduler: True`, so nothing has to be started before
`law run`.  Without it luigi tries to reach `luigid` on `localhost:8082` and
waits in `Failed connecting to remote scheduler ... Retrying attempt 2 of 3`.
To use a central scheduler instead, set that option to `False` and start
`luigid`.

Single steps can be run on their own, e.g. only the plots of a model that is
already predicted:

```bash
law run hh4b.EfficiencyPlots --options-file <options> --seed 100
law run hh4b.RocPlot --options-file <options> --plot-name vbf_presel
```

## Everything of a training in one directory

A training is one directory, named after the day it was started and the
options file, and everything that belongs to it is inside:

```
<output base>/2026-01-15_out_<model>/out_seed_trainings_100/
    version_0/
        checkpoints/                     the training
        predict_<test>.h5                the prediction
        training_plots/                  the training metrics
    configs/
        efficiency_configuration_<model>.py
        roc_configuration_<model>.py     what the plots are made with
        registration.json
        journal/                         what every run of the pipeline did
    <model>.onnx                         the exported model
    efficiency_plots/<plot>/             the efficiency plots
    roc_plots/<plot>/                    the ROC plots
    law/*.json                           the markers law reads
    training-<cluster>.out, .err, .log   the condor job
```

The output base is the area served by the CERN website, so all of it can be
looked at in a browser:

```
/eos/user/x/xyz/php-plots/SPANet_studies/training_outputs
```

Both halves are configurable, `web_base` and `output_base` in `law.cfg`
(`$SPANET_WEB_BASE`, `$SPANET_OUT_DIR`), and `--output-base` for a single run.

The date is the day the directory is created, and it is read back afterwards,
never guessed: a model whose training is already there keeps writing into the
directory it is in, whatever today is, and only a training that does not exist
yet gets today's date.  The layouts used before -- an undated `out_<model>`,
and `out_spanet_outputs/out_<model>` -- are recognised as well, so a training
made before this change is still found and reused.  `--training-date
2026-01-15` pins the prefix when several directories could match, and
`--output-dir` replaces the path outright (see [A training in a directory of
its own](#a-training-in-a-directory-of-its-own)).

To collect the plots of every model in one place instead, as they were
before, set `eff_plot_base` / `roc_plot_base` in `law.cfg`; they then go to
`<base>/plots_<model>/<plot>/` again.

A training that was made before all this is not touched: law finds it, reports
it complete and leaves the configurations and the plots it made back then in
`law_work/configs/<model>/` and under the old plot bases.  Only what is made
from now on -- a step that is redone, an evaluation on another test file, a
new training -- is written into the training directory.

## The ONNX model, and the way back

What the analysis reads is not the checkpoint but an ONNX file exported from
it, on the machine the coffea files live on.  `hh4b.Performance` does that
last step too -- really last: the export waits for the configurations, the
metrics and every plot, so the plots are not held up behind a GPU that traces
a network, and the run ends with the model that comes out of it.  It happens
on lxplus, where the training is: the copy is a **push made
from lxplus**, the way the inputs were pushed to EOS, not a pull made on the
other machine.

| task | by hand, on lxplus |
|---|---|
| `hh4b.ExportModel` | `cd <run dir>/version_N && python -m spanet.export ./ <onnx dir>/<model>.onnx --gpu` |
| `hh4b.TransferModel` | `rsync <onnx dir>/<model>.onnx <me>@<analysis machine>:<directory>/` |

The ONNX file is named after the options file and written into the training
directory, next to the checkpoints it was exported from, the prediction and
the plots:

```
<run dir>/hh4b_pairing_vbf_ggf_all_Klambda_VBFPairing_JetTotal_DNNVars_VBFNoKinCut_ClassLoss7.onnx
```

`onnx_base` in `law.cfg` (`$SPANET_ONNX_DIR`) collects the models of every
training in one directory instead, the way `eff_plot_base` does for the plots.
`--onnx-dir` and `--onnx-file` change either half for a single run, e.g. to
keep the shorter names used so far:

```bash
law run hh4b.Performance --options-file <options> \
    --onnx-file vbf_ggf_all_Klambda_HiggsPairing.onnx
```

### Where it is copied to

Nowhere, unless a destination is configured -- not everybody reads the models
from another machine.  The destination is the way back of the h5 inputs, so it
is configured the same way, in `law.cfg` on **lxplus**:

```ini
[hh4b_spanet]
onnx_host: xyz@t3ui03.psi.ch                  # where the analysis runs
onnx_remote_dir: /work/xyz/spanet_vbf_models  # where it reads the models
```

**Both of them have to be there for the copy to happen**, and neither has a
default: the host of the analysis machine cannot be guessed from lxplus.  With
them unset the model is exported and nothing is copied, which `hh4b.Performance`
says in its summary:

```
onnx model:       <run dir>/<model>.onnx
not copied:       no destination: set 'onnx_host' and 'onnx_remote_dir' in law.cfg ...
```

`$SPANET_ONNX_DIR`, `$SPANET_ONNX_HOST` and `$SPANET_ONNX_REMOTE_DIR` do the
same without editing the file, and `--onnx-host` / `--onnx-remote-dir` for a
single run.  An empty (or `local`) host copies into `onnx_remote_dir` without
ssh, which is what a directory on the same machine, or an already mounted one,
needs.

The export step says the same, with the command it would have run:

```
wrote <run dir>/<model>.onnx
not copied anywhere: set 'onnx_host' and 'onnx_remote_dir' in law.cfg to copy
it from here to the analysis machine, or run
  rsync -avh --partial <run dir>/<model>.onnx <user>@<analysis machine>:<directory>/
```

`--export yes` turns that into an error instead, for a run that must not end
without the copy.

It is `ssh`/`rsync` from lxplus outwards, so the destination has to be
reachable from there (an agent or a key, as for any other rsync); when it is
not, the printed command is what to run once it is.  The copy runs in the
session and not in the container -- `rsync` is not in the image -- while the
export enters it like the prediction does.

`--export` decides how far the chain goes:

| | exported | copied |
|---|---|---|
| `--export auto` *(default)* | yes | only when a destination is configured |
| `--export yes` | yes | yes, and the run fails when there is no destination |
| `--export no` | no | no |

The two steps also run on their own, which is the way to redo only the copy,
or to export a model that was trained long ago:

```bash
law run hh4b.ExportModel --options-file <options>
law run hh4b.TransferModel --options-file <options> --overwrite-plots
```

`--after-plots` is what makes the export wait; `hh4b.Performance` passes it,
and `law run hh4b.ExportModel` on its own waits for the training alone.

`--export-args` forwards anything else to `spanet.export`
(`--input-log-transform`, `--output-log-transform`, `--opset 15`, ...), and
`--gpu False` traces the network on the CPU -- the same flag the prediction
uses, since both run on lxplus.

The export belongs to the training, not to the sample the model is evaluated
on: an evaluation on another test file (`--test-file`, `--eval-tag`) does not
export anything again, exactly as the training metric plots are made once.

A model that is trained again replaces its own ONNX file, because the name
follows the model and not the `version_N`: `--overwrite` exports the new
training over it, and so does a `version_N` that somebody else added (the
export records the training it was made from, like every other step).
`--onnx-file <name>.onnx` keeps the two apart when both are needed.

## The regions of the plots

Every efficiency and ROC plot is made in a region, and the region is part of
the arguments of its entry in `law.cfg` -- `-r <region>`, what
`efficiency_studies.py` and `ROC_plots.py` call it:

```ini
[efficiency_plots]                                    # -> subdirectory
VBFEff_vbf_no_kin_cuts: --vbf -c 1 -ih -r vbf_no_kin_cuts -k
VBFEff_vbf_presel:      --vbf -c 1 -ih -r vbf_presel -k
HiggsEff_ggF_inclusive:   -c 0 -r inclusive -k --histo-mass      # Higgs pairing, ggF events
HiggsEff_VBF_inclusive:   -c 1 -r inclusive -vl -k --histo-mass  # Higgs pairing, VBF events
HiggsEff_ZZ_inclusive:    -c 2 -r inclusive -k --histo-mass      # ZZ events
HiggsEff_ZH_inclusive:    -c 3 -r inclusive -k --histo-mass      # ZH events

[roc_plots]
inclusive:                     -r inclusive -klb 1 all -s 0.8
vbf_no_kin_cuts:               -r vbf_no_kin_cuts -klb 1 all -s 0.8
vbf_presel:                    -r vbf_presel -klb 1 all -s 0.8
signal_region_vbf_no_kin_cuts: -r signal_region_vbf_no_kin_cuts -klb 1 all -s 0.8
signal_region_vbf_presel:      -r signal_region_vbf_presel -klb 1 all -s 0.8
```

So `hh4b.Performance` makes every plot listed there, each in its own region
and its own subdirectory, and a new combination is an entry more.  The name
of every efficiency entry is what it measures followed by its region,
`<what>_<region>`, and it is the name of the subdirectory as well.

`HiggsEff_ggF_inclusive` and `HiggsEff_VBF_inclusive` are the same Higgs
pairing efficiency, the first on the ggF events (class 0) and the second on
the VBF ones (class 1), both without any selection.  `-vl` gives the points
of `HiggsEff_VBF_inclusive` the couplings of the VBF samples as labels, since
the `kl` stored for them is really $\kappa_{2V}$ -- what `--vbf` does for the
`VBFEff_*` plots.  A model whose event file defines no Higgs resonance does
not make it (`not made: HiggsEff_VBF_inclusive (... defines no Higgs
resonance)`), like `HiggsEff_ggF_inclusive`.

The `signal_region_*` ROC curves are the `vbf_no_kin_cuts` and `vbf_presel`
ones restricted to the signal region as well: both Higgs candidates within
$R_{HH} = \sqrt{(m_{H_1} - 125)^2 + (m_{H_2} - 120)^2} < 30$ GeV.  The masses
are read from `INPUTS/HiggsLeading/mass` and `INPUTS/HiggsSubLeading/mass` of
the files.  A plot whose model has no such inputs is not made, and the other
models of the configuration that lack them are left out of the curves (see
[And which samples a plot needs](#and-which-samples-a-plot-needs)).

To change the region without touching `law.cfg`, `--region` replaces the one
of every entry for that run:

```bash
# no selection at all
law run hh4b.Performance --options-file <options> --region inclusive

# the VBF preselection, for plots configured with another region
law run hh4b.Performance --options-file <options> --region vbf_presel

# one plot, one region
law run hh4b.EfficiencyPlot --options-file <options> \
    --plot-name VBFEff_vbf_presel --region 4b
```

The regions are the ones `utils/helpers.py` knows: `inclusive`,
`vbf_no_kin_cuts`, `vbf_presel`, `4b`, `4M`, `3M`, `2M`, `3T1M`, `3T1L`,
`signal_region`, and any of them joined with `_`, which asks for all of them
at once, e.g. `signal_region_vbf_presel`.
`signal_region` is the HH signal region of the analysis
(`hh4b_signal_region` in `AnalysisConfigs/configs/HH4b_common/custom_cuts_common.py`):
`Rhh = sqrt((m_H1 - 125)^2 + (m_H2 - 120)^2) < 30` GeV, with the masses read
from `INPUTS/HiggsLeading/mass` and `INPUTS/HiggsSubleading/mass` of the file,
which must therefore contain them.

The plots of a region given this way are kept apart from the configured ones,
so nothing is overwritten and the two can be compared:

| | configured | `--region inclusive` |
|---|---|---|
| plots | `efficiency_plots/VBFEff_vbf_presel/` | `efficiency_plots/VBFEff_vbf_presel_inclusive/` |
| marker | `law/efficiency_VBFEff_vbf_presel.json` | `law/efficiency_VBFEff_vbf_presel_inclusive.json` |
| summary | `law/performance.json` | `law/performance_inclusive.json` |

The configured `-r` is replaced, not repeated, and the arguments a plot really
ran with are in its marker:

```json
"arguments": "--vbf -c 1 -ih -k -r inclusive"
```

`--plot-args` still appends anything else to a single plot, and `--region`
combines with `--test-file`: the suffixes stack, e.g.
`law/performance_4b_<evaluation>.json`.

## Evaluate an existing model on another test file

Nothing has to be trained again: `hh4b.Training` adopts the trained
`version_N` that is already there, so the same command evaluates a model on a
different sample by pointing it at that sample.

```bash
law run hh4b.Performance \
    --options-file options_files/HH4b/vbf_ggf/<model>.json --seed 100 \
    --test-file /eos/user/x/xyz/spanet_infos/spanet_inputs/vbf/<dir>/<other>_test.h5
```

It predicts on that file, registers the model against it and produces every
efficiency and ROC plot, as for the model's own test file.

The evaluation gets a name, printed as `evaluation:` in the summary and
derived from the tokens that the two file names do not share (e.g.
`vbfPresel...` for a model whose own test file is the `vbfNoKinCut` one), or
from the directory when the two names are equal. It keeps the evaluations
apart, so a model evaluated on several samples does not overwrite itself:

| | own test file | another test file |
|---|---|---|
| prediction | `predict_<test>.h5` | `predict_<evaluation>_<test>.h5` |
| configurations | `<run dir>/configs/` | `<run dir>/configs_<evaluation>/` |
| plots | `<run dir>/efficiency_plots/<plot>/` | `<run dir>/efficiency_plots/<evaluation>/<plot>/` |
| summary | `law/performance.json` | `law/performance_<evaluation>.json` |
| legend | the usual label | the label plus ` - <evaluation>` |

The evaluation is part of the prediction name as well, so two samples whose
files share a basename but sit in different directories cannot produce the
same prediction.  The training metric plots are *not* redone: they describe
the training, not the sample, so they are made once, with the model's own test
file.

`--eval-tag <name>` replaces the derived name when it is too long or not
telling enough, and `--plot-dir` still overrides the plot directory outright.
`--model-version N` pins a version other than the latest.

### A training in a directory of its own

The training directory is derived from the date, the options file name and
the seed,

```
<output base>/<YYYY-MM-DD>_out_<options basename>/out_seed_trainings_<seed>/version_N
```

which a directory that was renamed, or one made before the pipeline existed,
does not follow.  `--output-dir` replaces that whole path with the directory
that holds the `version_N` subdirectories:

```bash
law run hh4b.Performance \
    --options-file options_files/HH4b/vbf_ggf/<model>.json \
    --output-dir /eos/user/x/xyz/some/place/a_training_of_mine \
    --test-file /eos/user/x/xyz/.../<other>_test.h5
```

The training there is adopted, the prediction of the new test file is written
next to its `version_N`, and so are the markers -- the directory has to be
writable.  Everything that is *named* keeps following the options file: the
generated configurations, the plot directories, the truth key and the legend.

`--output-base <the directory their trainings are in>` stays the shorter way
when the directory does follow the convention but lives somewhere else, e.g.
under the EOS of a colleague.

Two trainings of the same options file in two directories would share those
names; `--suffix _<something>` gives the second one an identity of its own:

```bash
law run hh4b.Performance --options-file <options> \
    --output-dir /eos/user/x/xyz/some/place/a_training_of_mine --suffix _mine
```

Single steps work the same way, e.g. only the predictions:

```bash
law run hh4b.Predict --options-file <options> --test-file <other test file>
```

## What is overwritten, and when

law runs a step only when one of its outputs is missing.  Everything follows
from that:

* repeating a command that already went through does nothing at all;
* a command that stopped halfway carries on where it stopped;
* a result that is finished is never replaced -- unless you ask for it.

Asking for it is `--overwrite`, or `--overwrite-plots` when the data is to be
kept: "redo this step" and "replace what this step wrote" are the same thing,
so the question is always *which steps are redone*.

### What each step writes

| step | what it (re)writes when it runs |
|---|---|
| `hh4b.ConvertDataset` | `<prefix><collection>_{train,test}.h5` next to the coffea file |
| `hh4b.TransferDataset` | the same h5 files in the destination directory on the training machine |
| `hh4b.Training` | a new `version_N/` -- **only** with `--overwrite`, otherwise it adopts the one that is there |
| `hh4b.Predict` | `version_N/predict_<test file>.h5` |
| `hh4b.RegisterModel` | `<run dir>/configs/{efficiency,roc}_configuration_<model>.py` and `registration.json` |
| `hh4b.TrainingMetrics` | `version_N/training_plots/` |
| `hh4b.EfficiencyPlot`, `hh4b.RocPlot` | everything the plotting script writes into `<run dir>/{efficiency,roc}_plots/<plot name>/` |
| `hh4b.ExportModel` | `<onnx dir>/<model>.onnx` |
| `hh4b.TransferModel` | the same file in `onnx_remote_dir` on the analysis machine |
| `hh4b.Performance`, `hh4b.Dataset` | only their summary |

Every step also writes a small marker under `<run dir>/law/` (a dataset step:
under `<coffea dir>/law/`).  That is the bookkeeping law reads to know what is
done; it is rewritten whenever the step runs.

### Which steps a flag redoes

Two flags, and both reach every step below the one they are given to:

| flag | steps redone |
|---|---|
| *(none)* | the ones whose outputs are missing |
| `--overwrite-plots` | the step it is given to and every step below it, **except** the conversion, the transfer, the training, the prediction and the ONNX export |
| `--overwrite` | the step it is given to and every step below it, whatever it is |

`--overwrite` redoes the data as well: it trains the model again, predicts
again, and on the analysis machine converts the coffea file again.  On
`hh4b.Performance` it is therefore the full chain, condor job included, which
takes as long as the first time.

`--overwrite-plots` is the one for everything that is drawn from a prediction
that is fine: it never costs a GPU or a conversion.  Given to a step directly
it still redoes *that* step, which is how a copy is repeated without exporting
the model again (`law run hh4b.TransferModel --overwrite-plots`).

The training is the one step that is not replaced but *added to*: a new
`version_N` appears next to the one that is there, and everything below is
made from it.  The previous training, its checkpoints and its prediction stay
on disk.  `--model-version N` therefore still reaches them, and asking for
both at once (`--overwrite --model-version N`) is refused rather than guessed.

### Spelled out

With a model that is trained and predicted,

```bash
law run hh4b.Performance --options-file <options> --overwrite-plots
```

replaces exactly these:

```
<run dir>/configs/efficiency_configuration_<model>.py
<run dir>/configs/roc_configuration_<model>.py
<run dir>/configs/registration.json
<run dir>/efficiency_plots/<every efficiency plot>/*
<run dir>/roc_plots/<every ROC plot>/*
<run dir>/version_N/training_plots/*
<run dir>/law/*.json                     (the markers of the steps above)
```

and leaves these untouched:

```
<run dir>/version_N/checkpoints/*        the training
<run dir>/version_N/predict_*.h5         the prediction
<onnx dir>/<model>.onnx                  the exported model
the h5 input files
utils/performance/..., utils/roccurves/...   the configurations tracked in git
everything that belongs to another --test-file / --eval-tag evaluation
```

The same command with `--overwrite` trains again.  It creates

```
<run dir>/version_N+1/checkpoints/*       the new training
<run dir>/version_N+1/predict_*.h5        its prediction
<run dir>/version_N+1/training_plots/*    its metric plots
```

and replaces `<onnx dir>/<model>.onnx` with the export of the new training,
since that file is named after the model.

replaces the same configurations, plots and markers as above -- they are named
after the model, so they now describe `version_N+1` -- and still leaves
`version_N` exactly as it was.

On the analysis machine, `--overwrite` is what makes a conversion run again
with different flags, replacing the h5 next to the coffea file and the copies
of them on the training machine:

```bash
law run hh4b.Dataset --dataset <name> --convert-args="-n" --overwrite
```

### When law redoes something you did not ask for

Only one case: a step whose outputs were made for a **training that has since
been replaced** counts as unfinished, and is redone without `--overwrite`.
See the next section.

### When law refuses instead

A step that would write into a directory holding files law did not put there
stops and names them:

| step | what it refuses to touch |
|---|---|
| `hh4b.TransferDataset` | files already in the destination directory on the training machine (checked over ssh) |
| `hh4b.TransferModel` | an ONNX file of that name already in `onnx_remote_dir` on the analysis machine (checked over ssh) |
| `hh4b.TrainingMetrics`, `hh4b.EfficiencyPlot`, `hh4b.RocPlot` | a plot directory that exists and is not empty |

Typically these are plots made by hand, before the pipeline existed.  Either
`--overwrite-plots` to replace them, or `--plot-dir <other name>` to leave them
alone and send the new plots elsewhere.

What a step declares as its *own* output is not protected against that step:
law only runs it when one of those outputs is missing, so whatever is still
there is the leftover of an attempt that did not finish -- refusing it would
leave the step unable to ever complete.  A half written registration, for
instance, is simply rewritten:

```
<run dir>/configs/registration.json     # there
<run dir>/configs/*_configuration_*.py  # gone
```

## A new training replaces what was derived from the old one

Only the prediction file carries the `version_N` directory in its name; the
generated configurations, the plots and the markers are named after the model.
Every result therefore records the training it belongs to, and law redoes it
when that training is no longer the current one:

```bash
law run hh4b.Performance --options-file <options> --overwrite   # version_1
```

That is one command: it trains into `version_1`, predicts there, rewrites the
configurations against the new prediction, redraws the plots and exports the
new training to ONNX.  The same
happens when the training is made separately, or by somebody else -- a
`version_N` that appears is enough:

```bash
law run hh4b.Training --options-file <options> --overwrite   # version_1
law run hh4b.Performance --options-file <options>            # no flag needed
```

The second command finds the configurations and the plots of `version_0` and
redoes them, without `--overwrite`: the plots that are in the way are the ones
law itself made for `version_0`.  Plots that law did not make are still
protected.

Without this, the second command would have reported the whole chain complete
and the efficiency and ROC plots would have kept showing `version_0`.

`--model-version N` follows that version instead of the latest one.  The plot
directory is shared by every version of a model, so going back to an earlier
one redraws it; `--plot-dir` keeps the two apart.

## Derived names

Everything follows from the options file, exactly like in the manual
procedure:

| value | rule | example |
|---|---|---|
| test file | `training_file` with `_train.h5` -> `_test.h5` and every `PtFlatten` removed | `..._vbfNoKinCut..._test.h5` |
| prediction | `predict_<test basename>` in the version directory | `predict_FixMASK_..._test.h5` |
| `true_dict` key | the existing entry pointing at the test file, else the options basename with `hh4b_pairing_vbf_ggf_all_Klambda_` -> `9jets_all_Klambda_` and the training-only tokens (`ClassLoss7`, `300e`, `PtFlatten`) dropped | `9jets_all_Klambda_VBFPairing_JetTotal_DNNVars_VBFNoKinCut` |
| label | the optional `plot_label` entry of the options file if present, else the tokens of the options basename joined with ` - `, `DNNVars` -> `DNN Vars`, ` Train` after `VBFNoKinCut` | `VBF pair+clas - JetTotal - DNN Vars - VBFNoKinCut Train - ClassLoss7` |
| color | the color the model already has in a configuration, else the first unused one of the palette (identical in both configurations) | `teal` |
| plot directory | `plots_` + options basename without the `hh4b_pairing_vbf_ggf_all_Klambda_` prefix | `plots_VBFPairing_JetTotal_DNNVars_VBFNoKinCut_ClassLoss7` |

The legend label of a model can be fixed in the options file itself with the
optional key `plot_label`, e.g. `"plot_label": "SPANet VBF (JetTotal)"`: it is
then used in every plot -- efficiencies, ROC curves and training metrics --
instead of the derived one (`--label` still takes precedence, and an evaluation
on another test file still appends ` - <evaluation>`).  Without the key the
label is derived as above.

Each of them can be overridden: `--test-file`, `--eval-tag`, `--label`,
`--color`, `--true-key`, `--plot-dir`, `--output-dir` (the training directory
itself, see above), and `--extra-spanet-keys` / `--extra-true-keys` (JSON
dicts) for entries such as `{"jet_coll": "JetVBF"}`.

## The jets and the resonances, from the event file

The efficiency and the ROC scripts need to know which collection holds which
jets; the entries carry it, and the event file of the model already says it.
`hh4b.RegisterModel` reads `event_info_file` from the options file and fills
the keys in -- and the same file decides which plots are made at all, see
below:

| key | where it comes from | in |
|---|---|---|
| `jet_coll_higgs` | the sequential input the Higgs daughters are taken from, or the one that carries the targets when there is no Higgs resonance | both entries |
| `jet_coll_vbf` | the sequential input of the VBF daughters, when it is not the same one | both entries |
| `n_higgs_jets` | `0` when the VBF jets have a collection of their own, otherwise the four leading jets of the single collection (the default of the script) | both entries |
| `offset_jet_idx_higgs`, `offset_jet_idx_vbf` | minus the slots of the collections *before* the one of that resonance: SPANet numbers the jets over its sequential inputs concatenated, the file stores them per collection | the model entry |
| `resonances` | the `RESONANCES_DICT` entry whose daughters are the ones of the event file: `h1: b1 b2`, `h2: b3 b4` is `OLD_RESONANCES`, `h2: b1 b2` is `DEFAULT_RESONANCES`; `--resonances <set>` forces it | both entries |
| `higgs`, `vbf` | whether the event file defines the Higgs resonances and the VBF one; in the model entry which pairings the prediction holds, in the truth entry which ones the file holds; `--higgs yes|no` / `--vbf yes|no` force them in the model entry | both entries |

`efficiency_studies.py` asks the entry which pairings the file holds before
computing an efficiency, so a model whose event file has only the VBF
resonance is registered as

```python
"higgs": False,
"vbf": True,
```

and the Higgs efficiency is neither computed nor plotted for it.  Both keys
are always written, so the entry says what the prediction does *not* hold as
well.

The number of slots of a collection is read from the file the model is
evaluated on (`INPUTS/<collection>/MASK`), so two collections of four and five
jets give what the configurations of this repository say by hand:

```python
"jet_coll_higgs": "JetHiggs",       # INPUTS: SEQUENTIAL: JetHiggs, JetVBF
"jet_coll_vbf": "JetVBF",           # EVENT:  h1/h2 on JetHiggs, vbf on JetVBF
"n_higgs_jets": 0,
"offset_jet_idx_higgs": 0,          # JetHiggs is the first collection
"offset_jet_idx_vbf": -4,           # JetHiggs has four slots
"resonances": "DEFAULT_RESONANCES",
```

`resonances`, `higgs` and `vbf` are in the truth entry as well, because the
Run 2 method is evaluated on it: the names of the daughters are what it reads
the targets of the file with, exactly as the model entry does for the
prediction.

A collection whose name contains `VBF` is taken to hold the VBF jets alone,
which is what makes `n_higgs_jets` zero; `--extra-true-keys` overrides it, and
overrides every other key, for a sample that does not follow the convention.

### Which efficiencies are computed

`efficiency_studies.py` pairs the Higgs jets unless it is given
`--ignore-higgs`, and the VBF jets when it is given `--vbf`.  A resonance the
event file does not define is not in the prediction either, so those two flags
follow the event file rather than the entry alone:

| entry asks for | event file has `h1`, `h2`, `vbf` | only `vbf` | only `h1`, `h2` |
|---|---|---|---|
| Higgs and VBF (`--vbf`) | both, as configured | VBF, `-ih` added | Higgs, `--vbf` dropped |
| VBF alone (`--vbf -ih`) | as configured | as configured | *not made* |
| Higgs alone | as configured | *not made* | as configured |

So an entry asking for both efficiencies still produces the one the model has,
instead of failing, and the arguments are left untouched when they already
match the resonances.  The plot says so when it adapts them, and its marker
keeps what it really ran with:

```
the resonances of hh4b_..._JetHiggsGlobal.yaml give: -c 1 -r vbf_presel -k --vbf -ih
```

A plot with nothing left to compute is not made at all:

```
not made:         HiggsEff_ggF_inclusive (hh4b_..._JetVBF_DNNVars_JetHiggsGlobal.yaml defines no Higgs resonance)
```

Those are listed at the end of `hh4b.Performance` and kept in its summary
under `skipped_plots`.  Asking for one by name stops with the same
explanation instead of running into the failure.

The same two facts are in the entry of the generated configuration, as
`"higgs"` and `"vbf"`, which is what the script reads before computing an
efficiency at all.

### And which samples a plot needs

Whether the *resonances* allow a plot is known from the event file, before
anything runs.  Whether the *events* and the *inputs* are there is known from
the files, once the prediction exists; each plot looks at them before it
runs, and is not made when its model has nothing to show:

| what the plot asks for | looked for | example |
|---|---|---|
| the classes of `-c` (efficiency plots) | at least one event of one of them in the test file | `VBFEff_*` and `HiggsEff_VBF_*` need class 1, `HiggsEff_ZZ_*` class 2, `HiggsEff_ZH_*` class 3 |
| a region with `signal_region` in it | `INPUTS/HiggsLeading/mass` and `INPUTS/HiggsSubLeading/mass`, in the test file and in the prediction | `signal_region_vbf_no_kin_cuts`, `signal_region_vbf_presel`, or `--region signal_region_...` |

```
not made:         VBFEff_vbf_presel (..._test.h5 holds no event of class 1)
not made:         HiggsEff_ZZ_inclusive (..._test.h5 holds no event of class 2)
not made:         signal_region_vbf_presel (predict_..._test.h5 has no INPUTS/HiggsLeading/mass or INPUTS/HiggsSubLeading/mass, which the region 'signal_region_vbf_presel' needs)
```

The other models of the configuration are drawn from files of their own, so
the scripts look at those too: a model whose files lack the inputs of the
region is left out of the plot with a warning in the log, and the Run 2
reference of the efficiency plots without them stops the plot as below.

The events of the other models are not looked for in advance either:
`HiggsEff_ZZ_inclusive` and `HiggsEff_ZH_inclusive` ask for the class 2 and
3, which only a few test files hold.
When the files of no model have any of those events the script stops with

```
MISSING SAMPLES: no model has an event left: the file holds none of the
classes ['2'] in the region 'inclusive'
The script was NOT successful: it made no plot, because the samples it needs
are missing.
```

which is not a failure of the pipeline: the plot is reported as not made, the
run carries on and `hh4b.Performance` still finishes successfully.

Those entries pair the Run 2 candidates as HH, like every other plot; add
`--process-k` to them (in `law.cfg`, or with `--plot-args --process-k` for one
run) to use the k of each process instead -- 1.02 for ZZ, and 0.76 or 1.40 for
a Z and a Higgs, depending on which of the two is the leading one in pt.

```
not made:         HiggsEff_ZZ_inclusive (the samples or inputs it needs are missing from the test file)
```

The marker of that plot holds `"skipped"` instead of a plot directory, and the
log of the command (`<run>/configs/journal/latest/NNN_EfficiencyPlot.log`) has
the full output of the attempt.  Any *other* failure of the script still stops
the pipeline, as it should: only the message above is tolerated.

`ROC_plots.py` stops the same way, and is tolerated the same way, when no
model of the configuration has the inputs its region needs.

A file that has no class array at all is a different matter -- nothing can be
selected, so `-c` is ignored and every event is used, which is what it always
did; such a file is not skipped for its classes.

### And which ROC curves

A ROC curve is drawn from the classification of the prediction, which a model
that only pairs the jets does not have.  `hh4b.RocPlots` therefore makes no
plot at all when the `CLASSIFICATIONS` section of the event file is empty:

```yaml
CLASSIFICATIONS:          # nothing to draw a ROC curve from
```

```yaml
CLASSIFICATIONS:          # the ROC plots are made
  EVENT:
    - class
```

```
not made:         vbf_presel (hh4b_vbf_ggf_pairing.yaml has no CLASSIFICATIONS entry)
```

The efficiency plots of such a model are made as usual: pairing and
classification are independent.

## The generated configurations

`hh4b.RegisterModel` does **not** edit the configurations tracked in git.  It
writes

```
<run dir>/configs/efficiency_configuration_<model>.py
<run dir>/configs/roc_configuration_<model>.py
```

i.e. inside the training directory they describe, next to the plots they are
used for.

Which configuration is extended is `eff_base_config` / `$SPANET_EFF_BASE_CONFIG`
for the efficiency and `roc_base_config` / `$SPANET_ROC_BASE_CONFIG` for the
ROC curves -- both required, there is no default.  A path that is set but does not exist is reported
as such instead of failing later inside the plotting script.

The Run 2 method is evaluated on **this model's** true file, the very file the
model is compared against (`run2_dataset_MC` of the generated configuration is
the truth entry written below it), so the two numbers come from the same
events.  `--run2-dataset base` keeps the file the base configuration points
at, and `--run2-dataset <key>` picks another entry by name.

which import `utils/performance/efficiency_configuration_vbf_ggf.py` and
`utils/roccurves/roc_configuration_vbf_ggf.py` and add the entries of the new
model.  All models that are active in those base configurations are therefore
still drawn next to the new one; `--baseline-models none` (or a comma
separated list of keys) restricts the comparison.

To keep the new model permanently in the tracked configuration as well, add
`--update-base-config`: the entries are appended to the base files if they are
not there yet.

## What ran: the journal

Every `law run` writes what it did in a `journal` directory next to what it
produced -- for a model, the `configs` directory of its training:

```
<run dir>/configs/
    efficiency_configuration_<model>.py
    roc_configuration_<model>.py
    registration.json
    journal/
        20260917_101530_31415/
            run.log              everything the run printed, in order
            run.jsonl            the steps of that run, as JSON
            001_Training.log     the output of the first command
            002_Predict.log
            003_TrainingMetrics.log
        latest -> 20260917_101530_31415
```

so for the model of the example above the logs are in

```
/eos/user/m/mmalucch/php-plots/SPANet_studies/training_outputs/2026-01-15_out_hh4b_pairing_vbf_ggf_all_Klambda_VBFPairing_JetHiggsGlobal_DNNVars_VBFNoKinCut_ClassLoss7_2024/out_seed_trainings_100/configs/journal/latest/
```

An evaluation on another test file keeps its own, under
`configs_<evaluation>/journal/`, and the steps that convert a dataset write
theirs next to the h5 files they produce, in `<coffea dir>/journal/`.
`hh4b.Performance` and `hh4b.Dataset` print the path when they are done and
keep it in their summary.

`run.log` is what the run printed: every message of every step and the output
of every command it executed, in the order they appeared on the terminal.  For
a conversion it sits next to the h5 files that came out of it, so what was
converted and how is there to be read afterwards.

`run.jsonl` holds one JSON line per event: a step that started, finished or
failed, and every bash command with the directory it ran in, its exit code,
how long it took and the file its output went to.  The output is shown while
it runs, exactly as before, *and* kept in those files.

```bash
cd <run dir>/configs/journal/latest

# what the run did, in order
python3 -c 'import json
for line in open("run.jsonl"):
    e = json.loads(line)
    print(e["time"], e["task"], e.get("state") or e["command"])'

# the commands alone, ready to be pasted into a shell
python3 -c 'import json
for line in open("run.jsonl"):
    e = json.loads(line)
    if e["event"] == "command":
        print(e["command"])'
```

The marker of every step keeps its own commands as well, so
`<run dir>/law/<step>.json` answers "what exactly was executed to produce
this" without looking for the run it belonged to.

## Configuration

`law.cfg` in the repository root documents every option; nothing has to be set
because each one falls back to an environment variable and then to a default
derived from `$USER`:

| what | law.cfg (`[hh4b_spanet]`) | environment | default |
|---|---|---|---|
| checkouts | `spanet_main_dir` | `$SPANET_MAIN_DIR` | parent of this repository |
| coffea outputs | `coffea_base` | `$SPANET_COFFEA_BASE` | the current directory |
| dataset list | `dataset_config` | `$SPANET_DATASET_CONFIG` | `law_tasks/datasets.yaml` |
| conversion env | `conversion_env` | `$SPANET_CONVERSION_ENV` | the environment law runs in |
| xrootd door of `/pnfs` | `pnfs_door` | `$SPANET_PNFS_DOOR` | `root://t3dcachedb03.psi.ch:1094/` |
| transfer target | `remote_host`, `remote_input_base` | `$SPANET_REMOTE_HOST`, `$SPANET_REMOTE_INPUT_DIR` | `$USER@lxplus.cern.ch`, the remote user's `spanet_infos/spanet_inputs` |
| h5 inputs (lxplus) | `input_base` | `$SPANET_INPUT_DIR` | `<eos_base>/spanet_inputs` |
| virtual env | `spanet_env_dir` | `$SPANET_ENV_DIR` | `$VIRTUAL_ENV` |
| output base | `eos_base` | `$SPANET_EOS_BASE` | `/eos/user/${USER:0:1}/$USER/spanet_infos` |
| website area | `web_base` | `$SPANET_WEB_BASE` | `/eos/user/${USER:0:1}/$USER/php-plots/SPANet_studies` |
| trainings | `output_base` | `$SPANET_OUT_DIR` | `<web_base>/training_outputs` |
| efficiency plots | `eff_plot_base` | `$SPANET_EFF_PLOT_DIR` | the training directory |
| ROC plots | `roc_plot_base` | `$SPANET_ROC_PLOT_DIR` | the training directory |
| journal of a task without a training | `work_dir` | `$SPANET_LAW_WORK_DIR` | `<eos_base>/law_work` |
| exported models | `onnx_base` | `$SPANET_ONNX_DIR` | the training directory |
| where they are copied | `onnx_host`, `onnx_remote_dir` | `$SPANET_ONNX_HOST`, `$SPANET_ONNX_REMOTE_DIR` | nowhere: both have to be set, or the model is only exported |
| container | `apptainer_image`, `apptainer_binds` | `$SPANET_APPTAINER_IMAGE`, `$SPANET_APPTAINER_BINDS` | cmsml image; `/afs`, `/cvmfs`, the EOS home of `$USER` and all directories above |
| shared areas | `extra_binds` | `$SPANET_APPTAINER_EXTRA_BINDS` | bound on top of those, in the tasks and in the training jobs |
| conversion | `conversion_python` | `$SPANET_CONVERSION_PYTHON` | `python3` |
| conversion scripts | `converter_script`, `collections_module` | *(none)* | `utils/dataset/coffea_to_h5_direct.py` and its `collections_coffea_to_h5_direct.py` |
| efficiency configuration to extend | `eff_base_config` | `$SPANET_EFF_BASE_CONFIG` | **none, it has to be set** |
| ROC configuration to extend | `roc_base_config` | `$SPANET_ROC_BASE_CONFIG` | **none, it has to be set** |
| transfer | `rsync_options` | `$SPANET_RSYNC_OPTIONS` | `-avh --partial` |

The `[efficiency_plots]` and `[roc_plots]` sections define which plots are
produced: the key is the subdirectory, the value the arguments handed to the
plotting script.  Add a line there to add a plot to the pipeline.

The EOS areas holding the samples of the group are `extra_binds`, tracked in
`law.cfg` and bound both in the container of the tasks and in the one of the
training jobs; see [The bind mounts](#the-bind-mounts).

## Trainings

* An existing trained `version_N` is reused.  `--overwrite` starts a new
  training anyway, in a new `version_N`; `--model-version N` pins a specific
  version, and `--output-dir` points at a training directory that does not
  follow the naming convention.
* The `.out`, `.err` and `.log` of the condor job are written into the
  training directory itself, next to the `version_N` directories, and not into
  the repository.
* A job of this training that is still in the queue is picked up instead of
  submitting a second one.
* `--job-config jobs/config/training_1gpu_3d.yaml` selects the condor
  configuration, `--train-args "..."` forwards arguments to `spanet.train` and
  `--checkpoint <file>` resumes from a checkpoint.
* `--ngpu`, `--ncpu` and `--memory` (in MB) override the resources of
  `--job-config` for this submission; they do not change the identity of the
  training.  Remember that `batch_size` in the options file is per GPU.
* These are parameters of `hh4b.Training`: from `hh4b.Performance` (or any
  task above the training) give them with the task prefix, e.g.

  ```bash
  law run hh4b.Performance --options-file <options.json> \
      --hh4b.Training-job-config jobs/config/training_4gpu_1w.yaml \
      --hh4b.Training-memory 64000
  ```
* The task polls the queue every `--poll-interval` seconds (5 min) and gives up
  after `--max-wait-hours` (72).  Because a training takes hours, run law
  inside `tmux`/`screen`, or submit with `--no-wait` and rerun the pipeline
  once the job is done (the resubmission is skipped, the queued job is picked
  up again).
* `--local-training` runs `jobs/training.sh` in the current session instead
  (use `lxplus-gpu`).

The steps after it take their own arguments the same way: `--predict-args` and
`--prediction-checkpoint` for `spanet.predict`, `--export-args` for
`spanet.export`, `--metrics-args` for the training metric plots, `--plot-args`
for a single efficiency or ROC plot.  `--gpu False` moves the payloads that
can use a GPU -- the prediction and the export -- onto the CPU.

## Containers

Payloads that need the CMS ML image (prediction, plots) are wrapped in
`apptainer exec ... bash -c "source <env>/bin/activate && ..."` automatically.
`--apptainer no` skips the container (when law is already started inside one),
`--apptainer yes` forces it; the default `auto` detects it.

Two steps stay outside it in any case.  The dataset tasks run on the analysis
machine in its own environment, so they never enter the container unless
`--apptainer yes` is given, and they only activate `conversion_env` if it is
configured.  `hh4b.TransferModel` copies a file that is already there: `rsync`
and `ssh` are not in the image, so it runs them in the session itself, whatever
`--apptainer` says.  `hh4b.ExportModel` does enter it, like the prediction,
because `spanet.export` needs the environment.

### The bind mounts

/afs, /cvmfs, the EOS home of `$USER` and every directory configured in
`law.cfg` are bound anyway.  The areas that are shared inside the group are
`extra_binds` in `law.cfg`, so they are tracked with the repository and
nobody has to export anything:

```ini
[hh4b_spanet]
extra_binds: /eos/user/t/tharte, /eos/user/n/nkontaxa
```

They are added to the container of the tasks **and** to the one of the
training jobs, which is where the samples of somebody else have to be
readable: `jobs/submit_to_condor.py` reads the same setting (with the standard
library, it does not need law) and puts them into the `SINGULARITY_BIND_EXPR`
of the submission, next to /afs, the EOS home and the credential directories.

`$SPANET_APPTAINER_EXTRA_BINDS` adds paths to that list, on both sides,
without editing the file; `apptainer_binds` / `$SPANET_APPTAINER_BINDS`
replaces the ones bound by default for the tasks.  A path that does not exist
is left out of the `apptainer exec` of a task, since apptainer refuses to bind
it, and kept for the jobs, whose worker node is not this machine.

Flags that are on by default are switched off by passing the value explicitly,
e.g. `--gpu False` to predict and export on the CPU.  The three that follow the event
file -- `--higgs`, `--vbf` and `--apptainer` -- take `auto`, `yes` or `no`
instead, `auto` being what is derived.
