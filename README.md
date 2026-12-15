# HH4b_SPANet

Repository with [SPANet](https://github.com/matteomalucchi/SPANet) configuration for HH4b analysis. Originally forked from <https://github.com/mmarchegiani/ttHbb_SPANet>.

> [!TIP]
> The whole chain described below -- dataset conversion, training, predictions,
> training metrics, efficiency and ROC plots -- is automated with
> [law](https://github.com/riga/law):
> `law run hh4b.Dataset --dataset-config <coffea dir>/dataset.yaml`
> on the machine with the coffea files, then
> `law run hh4b.Performance --options-file <options>` on lxplus, each running
> only the steps that are missing. See [`law_tasks/README.md`](law_tasks/README.md)
> and the [Automated pipeline with law](#automated-pipeline-with-law) section.

## Running SPANet within the `cmsml` docker container

In order to use the SPANet package we use the prebuilt **apptainer** image for machine learning applications in CMS, [`cmsml`](https://hub.docker.com/r/cmsml/cmsml).

First we activate the apptainer environment on **lxplus** with the following command (Some of the paths may have to be edited according the the personal setup):

```bash
apptainer shell -B /afs -B /eos/user/${USER:0:1}/${USER} -B /eos/user/m/mmalucch/ -B /eos/user/t/tharte -B /etc/sysconfig/ngbauth-submit -B ${XDG_RUNTIME_DIR} --env KRB5CCNAME="FILE:${XDG_RUNTIME_DIR}/krb5cc" --nv /cvmfs/unpacked.cern.ch/registry.hub.docker.com/cmsml/cmsml:latest
```

> [!TIP]
> We advise to create an alias to activate the apptainer in your `.bashrc`, for example:
>
> ```bash
> alias spanet_singularity='apptainer shell -B /afs -B /eos/user/${USER:0:1}/${USER} -B /eos/user/m/mmalucch -B /eos/user/t/tharte -B /etc/sysconfig/ngbauth-submit -B ${XDG_RUNTIME_DIR} --env KRB5CCNAME="FILE:${XDG_RUNTIME_DIR}/krb5cc" --nv /cvmfs/unpacked.cern.ch/registry.hub.docker.com/cmsml/cmsml:latest'
> ```
>
> From now on the activation of the apptainer will be indicated with the alias `spanet_singularity`

All the common packages for machine learning applications are now available in a singularity shell.
We can proceed by installing `SPANet` in a virtual environment inside this Docker container:

```bash
# Clone locally the SPANet repository
git clone git@github.com:matteomalucchi/SPANet.git

# Clone locally the HH4b_SPANet repository
git clone git@github.com:matteomalucchi/HH4b_SPANet.git

# Enter the singularity
spanet_singularity

# Create a local virtual environment using the packages defined in the apptainer image
python -m venv --system-site-packages spanet_env

# Activate the environment
source spanet_env/bin/activate

cd HH4b_SPANet
pip install -r requirements.txt

# Install in EDITABLE mode
cd ../SPANet
pip install -e .

# Install the HEPPlotter class
pip install --upgrade  --no-cache-dir git+https://github.com/matteomalucchi/AnalysisConfigs.git
```

The next time the user enters in the apptainer the virtual environment needs to be activated.

```bash
#Enter the singularity
spanet_singularity

# Activate the virtual environment
source spanet_env/bin/activate
```

To check that SPANet is correctly installed in the environment, run the following command:

```bash
python -m spanet.train --help
```

> [!IMPORTANT]
> To Install the `HEPPlotter` class you can use
>
> ```bash
> pip install --upgrade  --no-cache-dir git+https://github.com/matteomalucchi/AnalysisConfigs.git
> ```
>
> This command should be executed every time you want to pull from the AnalysisConfigs repository and update the `HEPPlotter`.
> If it doesn't update, you should first uninstall it with `pip uninstall configs` and then install it again with the command above.

## Dataset creation

To convert the coffea files outputs of [PocketCoffea](https://pocketcoffea.readthedocs.io/en/latest/?badge=latest) (see [HH4b README](https://github.com/matteomalucchi/AnalysisConfigs/blob/main/configs/HH4b_common/README.md) for further information) into h5 files used as input for SPNANet, you can use `utils/dataset/coffea_to_h5_direct.py` script with the following instructions:

```bash
python utils/dataset/coffea_to_h5_direct.py --input <input_coffea_file> --output <output_h5_file>  --regions <list_of_regions_per_class> --class-labels <list_of_classes> --jets <jet_collections_to_convert> --max-jets <max_num_jets_or_pairing> --train-frac <fraction_used_for_training> [--no-shuffle] 

# example for ggf spanet training
python utils/dataset/coffea_to_h5_direct.py --input output_all.coffea --output spanet_training_input.h5  --regions 4b_region --class-labels GluGlu --jets JetTotalSPANetPtFlattenPadded JetTotalSPANetPadded --max-jets 5

# example for vbf ggf spanet training
python utils/dataset/coffea_to_h5_direct.py --input output_all.coffea --output spanet_training_input.h5  --regions 4b_region 4b_region --class-labels GluGlu VBF --jets JetTotalSPANetPtFlattenPadded JetTotalSPANetPadded --max-jets 9

# example for HH4b vs Bkg spanet classification 
python utils/dataset/coffea_to_h5_direct.py --input output_all.coffea --output spanet_training_input.h5  --regions 2b_signal_region_postW 4b_signal_region --class-labels DATA GluGlu --jets JetGoodFromHiggsOrdered --max-jets 5
```

The class labels are saved in the `class_labels` attribute of the h5 files (`h5py.File(path).attrs["class_labels"]`): the label at position `i` is the process of class `i` in `CLASSIFICATIONS/EVENT/class`.

> [!IMPORTANT]
> When creating on a file for training where pT of the jets is flattened, remember to also create the corresponding file where pT is not flattened to later evaluate the model!


> [!NOTE]
>See [utils/dataset/README.md](utils/dataset/README.md) for full instructions, all CLI options, and how to configure jet and global-variable collections.

<details>
<summary> Legacy dataset creation (outdated instructions)  </summary>

### Legacy dataset creation (outdated instructions)

#### Coffea to H5 conversion

In order to create the `.h5` dataset from the `.coffea` output file, one can use the following command:

```bash
cd HH4b_SPANet
python utils/dataset/coffea_to_h5.py -i input.coffea

# e.g.
python3 /work/tharte/HH4b_SPANet/utils/dataset/coffea_to_h5.py -i $1/output_all.coffea -o $TMPDIR/ -r -c 4b_region
```

This code can also be run in a slurm job using a small script. The script has to be adapted a bit and has hardcoded paths. But the idea is, to have such a script in the folder, where you run it and then you can just execute: `sbatch coffea_to_h5.sh`:

```
#!/bin/bash
#
#SBATCH --mem=6000M
#SBATCH --job-name=coffea_to_h5
#SBATCH --account=t3
#SBATCH --time 01:00:00
#SBATCH --cpus-per-task 24
#SBATCH -o %x-%j.out    # replace default slurm-SLURM_JOB_ID.out; %x is a job-name (or script name when there is no job-name)
#SBATCH -e %x-%j.err    # replace default slurm-SLURM_JOB_ID.err

echo HOME: $HOME 
echo USER: $USER 
echo SLURM_JOB_ID: $SLURM_JOB_ID
echo HOSTNAME: $HOSTNAME

# each worker node has local /scratch space to be used during job run
mkdir -p /scratch/$USER/${SLURM_JOB_ID}
export TMPDIR=/scratch/$USER/${SLURM_JOB_ID}

echo InputFileDir: $1/output_all.coffea

python /work/tharte/HH4b_SPANet/utils/dataset/coffea_to_h5.py -i $1/output_all.coffea -o $TMPDIR/ -r -c inclusive_region
cp $TMPDIR/* $1

rm -rf $TMPDIR
```

TODO: This script will be made more agnostic and put into the repo for easier use.

#### Coffea to Parquet conversion

In order to create the `.parquet` dataset from the `.coffea` output file, one can use the following command:

```bash
cd HH4b_SPANet
python utils/dataset/coffea_to_parquet.py -i input.coffea -o output_folder

# Explicit example
python3 /work/tharte/HH4b_SPANet/utils/dataset/coffea_to_parquet.py -i ./output_all.coffea -o . -c 4b_region
```

The script will produce an output file for each sample in the `.parquet` format, saved in the folder `output_folder`.

#### Parquet to H5 conversion

Once the `.parquet` file is saved, the `.h5` file in the SPANet format can be produced using the following command:

```bash
python utils/dataset/parquet_to_h5.py -i input.parquet -o output.h5

# Explicit example (saving to a scratch partition)
python3 /work/tharte/HH4b_SPANet/utils/dataset/parquet_to_h5.py -i ./*.parquet -o /scratch/<user>/166814/ -f 0.8
```

</details>

## Create the SPANet configuration

The SPANet configuration is composed of two files: the `event_file` and the `option_file`. Further information can be found on the SPANet repository at [EventInfo](https://github.com/matteomalucchi/SPANet/blob/master/docs/EventInfo.md) and [Options](https://github.com/matteomalucchi/SPANet/blob/master/docs/Options.md).

> [!TIP]
> When writing the path to the `event_file` in the `option_file`, you should use the absolute path to the `event_file`. In order to make it compatible with also other users, you can use the environment variables defined in [this section](#train-on-htcondor). An example of this can found in [this `option_file`](./options_files/HH4b/vbf_ggf/hh4b_pairing_vbf_ggf_pairing_classification.json), where the key is written like this:
>
> ```json
>"event_info_file": "${SPANET_MAIN_DIR}/HH4b_SPANet/event_files/HH4b/vbf_ggf/hh4b_vbf_ggf_pairing_classification.yaml",
>```

### Configuration examples

In the following you can find some example configurations for the various tasks:

- **Jet pairing**: [`event_file`](./event_files/HH4b/hh4b_5jet_btagWP.yaml), [`option_file`](./options_files/HH4b/1_14_2_h4b_5jets_ptvary_loose_300_btag_wp_newLeptonVeto_3L1Cut_UpdateJetVetoMap.json)
- **Signal-background classification**: [`event_file`](./event_files/HH4b/classification/Kevin/variables/hh4b_classification_trial.yaml), [`option_file`](./options_files/HH4b/classification/Kevin/variables/hh4b_classification_trial.json)
- **Jet pairing + Signal-background classification**: [`event_file`](./event_files/HH4b/vbf_ggf/hh4b_vbf_ggf_pairing_classification.yaml),[`option_file`](./options_files/HH4b/vbf_ggf/hh4b_pairing_vbf_ggf_pairing_classification.json)

## Train SPANet model locally

In order to train the SPANet model locally, run the following command inside the apptainer and the virtual environment:

```bash
#Enter the singularity
spanet_singularity

# Activate the virtual environment
source spanet_env/bin/activate

python -m spanet.train -of <options_file> --gpus 1
python -m spanet.train -of options_files/HH4b/vbf_ggf/hh4b_pairing_vbf_ggf_pairing_classification.json --gpus 1
```

## Train on HTCondor

In order to train the SPANet model on HTCondor, one must first define 2 environment variables `SPANET_MAIN_DIR` and `SPANET_ENV_DIR`. It's advisable to do it in the `.bashrc` to having to define them only once. An example of such variables is given below.

```bash
export SPANET_MAIN_DIR="/afs/cern.ch/user/m/mmalucch" # main directory where the SPANet and HH4b_SPANet repositories are saved
export SPANET_ENV_DIR="/afs/cern.ch/user/m/mmalucch/spanet_env" # path to the virtual environment 
```

The jobs bind `/afs`, the EOS home of `$USER` and the output directory into the
container. To read samples from somebody else's EOS area, list the additional
paths in `SPANET_APPTAINER_BINDS`:

```bash
export SPANET_APPTAINER_BINDS="/eos/user/m/mmalucch,/eos/user/t/tharte"
```

Subsequently, one can use the following command outside the singularity but inside the venv:

```bash
# Activate the virtual environment
source spanet_env/bin/activate

python3 jobs/submit_jobs_seed.py -o <options_files/option_file.json> -c <jobs/config/config.yaml> -s <start_seed>:<end_seed> -a <"additional arguments to pass to spanet.train"> --suffix <directory_suffix> -out <output_dir>

# e.g.
python3 jobs/submit_jobs_seed.py -o options_files/HH4b/vbf_ggf/hh4b_pairing_vbf_ggf_pairing_classification.json -c jobs/config/training_1gpu_8h.yaml -s 100:100  -out /eos/user/m/mmalucch/spanet_infos/spanet_outputs/
```

The resources of the job are defined in the config file in `jobs/config/`: `job_flavour`, `ngpu`, `ncpu` and, optionally, `memory` (in MB, passed as `request_memory`; if not set the default of the slot is used). For multi-GPU trainings (e.g. `jobs/config/training_4gpu_1w.yaml`) note that SPANet uses DDP: each GPU runs its own process which loads the full dataset and its own `num_dataloader_workers`, so the memory and CPUs have to scale with the number of GPUs, and `batch_size` is per GPU.

### Tune the model on HTCondor

> [!IMPORTANT]
> Work in Progress

To run a hyperparameter scan, one can use the `spanet.tune` script, which can be run on HTCondor using the corresponding configuration. An example of the command is given in shown below. You can chose which hyperparameters and which values to scan in the `SPANet/spanet/tune.py` file.

```bash
# e.g.

python3 jobs/submit_jobs_seed.py -c jobs/config/tune_1gpu_20min.yaml -s 100:100 -o options_files/HH4b/vbf_ggf/hh4b_pairing_vbf_ggf_pairing_classification.json -out /eos/user/m/mmalucch/spanet_infos/spanet_outputs/
```

## Monitor training on TensorBoard

To monitor the training one can use TensorBoard with the following command inside the singularity:

```bash
#Enter the singularity
spanet_singularity

# Activate the virtual environment
source spanet_env/bin/activate

tensorboard --logdir <output_dir/version_[]>

# e.g.
tensorboard --logdir /eos/user/t/tharte/Analysis_data/spanet_output/version_0
```

This will print something like:

```
TensorBoard 2.X.X at http://localhost:6006/
```

### If running locally

If you are running on your local machine, simply open the link in your browser:

```
http://localhost:6006
```

### If running on a remote machine (e.g. lxplus)

Since TensorBoard runs on the remote machine’s `localhost`, you need to create an SSH tunnel to access it from your laptop.

From your **local machine**, run:

```bash
ssh -L 6006:localhost:6006 <user>@lxplus<node>.cern.ch
```

Then open in your local browser:

```
http://localhost:6006
```

This forwards your local port `6006` to the remote machine’s port `6006`, allowing you to access the TensorBoard interface securely.

### Monitoring multiple runs

If you want to compare different runs (e.g. `version_0`, `version_1`, `version_2`), point TensorBoard to the parent directory:

```bash
tensorboard --logdir /eos/user/t/tharte/Analysis_data/spanet_output/
```

TensorBoard will automatically display all available versions for comparison.

---

This allows you to monitor:

- Training and validation loss
- Classification metrics (e.g. accuracy)
- Learning rate schedules
- Other logged quantities

Press `CTRL+C` to stop the TensorBoard server.

## Plot training metrics (static, HEP-style)

As an alternative to the interactive TensorBoard interface, the script
`scripts/plot_training_metrics.py` reads the `metrics.csv` file saved
automatically by PyTorch Lightning in every `version_N/` directory and
produces static, publication-quality plots using the same **HEPPlotter**
style used throughout the repository.
This is faster than opening TensorBoard and gives you ready-to-share images
immediately after a training finishes.

> [!NOTE]
> The script reads `metrics.csv` by default (no extra dependencies).
> If that file is absent it falls back to parsing the raw
> `events.out.tfevents.*` binary files, which requires the `tensorboard`
> Python package to be installed.

### Plots produced

A detailed description of all metrics can be found at [SPANet/docs/TrainingMetrics.md](https://github.com/matteomalucchi/SPANet/blob/master/docs/TrainingMetrics.md)

| File name | Content |
|---|---|
| `total_loss` | Training and validation total loss vs epoch (solid / dashed) |
| `assignment_loss` | Per-particle jet-assignment loss (training + validation) |
| `detection_loss` | Per-particle particle-detection loss (training + validation) |
| `symmetric_loss` | Jensen–Shannon divergence (symmetry) loss |
| `regression_loss` | Regression auxiliary loss (if enabled) |
| `classification_loss` | Classification auxiliary loss (if enabled) |
| `validation_accuracy` | `validation_accuracy` and `validation_average_jet_accuracy` vs epoch |
| `jet_accuracy` | All `jet/accuracy_N_of_M` completeness metrics vs epoch |
| `particle_accuracy` | Particle-detection accuracy vs epoch |
| `purity` | Purity metrics vs epoch |
| `regression_{key}` | Per-key percent error and absolute error (if regressions are trained) |
| `classification_{key}` | Per-key accuracy breakdown (overall, per-class, weighted) |
| `learning_rate` | Learning-rate schedule vs step |

Plots are saved in a `training_plots/` subdirectory inside the version
directory (or in the directory specified with `-o`).

### Usage

```bash
# Enter the singularity and activate the virtual environment
spanet_singularity
source spanet_env/bin/activate

cd HH4b_SPANet
```

**Plot the most recent training version** (auto-detected):

```bash
python scripts/plot_training_metrics.py -d /eos/user/m/mmalucch/spanet_outputs/my_run
# plots saved to: /eos/.../my_run/version_N/training_plots/
```

**Plot a specific version directory**:

```bash
python scripts/plot_training_metrics.py -d /eos/user/m/mmalucch/spanet_outputs/my_run/version_3
# plots saved to: /eos/.../my_run/version_3/training_plots/
```

**Overlay all seeds / versions on the same plots** (e.g. to assess variability):

```bash
python scripts/plot_training_metrics.py \
    -d /eos/user/m/mmalucch/spanet_outputs/my_run \
    --all-versions
# plots saved to: /eos/.../my_run/version_0/training_plots/
```

**Compare two different training configurations** side-by-side:

```bash
python scripts/plot_training_metrics.py \
    -d /eos/spanet_outputs/run_A /eos/spanet_outputs/run_B \
    -l "Config A" "Config B" \
    -o ./comparison_plots
```

### CLI reference

| Argument | Default | Description |
|---|---|---|
| `-d / --dirs` | *(required)* | One or more training output directories |
| `-l / --labels` | directory names | Legend labels for each directory |
| `-o / --output-dir` | `<first-dir>/training_plots/` | Where to save the plots |
| `--all-versions` | off | Overlay all `version_N` subdirs (seeds study) |
| `--cmstext` | `Private Work` | CMS label text on each plot |
| `--lumitext` | `(13.6 TeV)` | Luminosity / energy label on each plot |

## Compute predictions

In order to compute the predictions from a previously trained SPANet model, one has to run the following command in the singularity:

```bash
#Enter the singularity
spanet_singularity

# Activate the virtual environment
source spanet_env/bin/activate

python -m spanet.predict <log_directory> predicitons.h5 -tf input.h5 --gpu
```

where `<log_directory>` is the output folder where the checkpoints of the trained SPANet model are saved, `predicitons.h5` is the customizable name of the output file containing the predictions and `input.h5` is the input `.h5` file in SPANet format. With the `--gpu` flag one can profit from the available GPUs.

> [!IMPORTANT]
> When evaluating a model trained on a file where the jet pT was flattened, remember to evaluate it on a file where the pT is not flattened to get the correct performance!

> [!TIP]
> To use the gpu locally, connect to `ssh <user>@lxplus-gpu.cern.ch`

## Convert to onnx for further use

To use the model afterwards with different frameworks, the easiest way is to have an `onnx` file. This can be exported easily like this from the singularity:

```bash
#Enter the singularity
spanet_singularity

# Activate the virtual environment
source spanet_env/bin/activate

python -m spanet.export <path_to_training>/out_seed_trainings_100/version_0/ <output_file_name>.onnx --gpu
```

Then copy the file from lxplus to the machine the analysis runs on:

```bash
rsync <output_file_name>.onnx <user>@<analysis machine>:/work/<user>/spanet_vbf_models/
```

Both steps are part of the law pipeline (`hh4b.ExportModel`,
`hh4b.TransferModel`), see
[Automated pipeline with law](#automated-pipeline-with-law).

## Performance

This repo contains also a script to determine the pairing efficiency and the ROC of the models. It runs on the files gained from `spanet.predict`.

### Run the efficiency script

To add a new model, you just have to add a sub-dictionary to the `spanet_dict` in the configuration for the efficiency script you want to use (e.g. `utils/performance/efficiency_configuration.py`)

```python
# e.g.
spanet_dict = {
    ...
    '5_jets_pt_btag_wp_300e_allklambda':{
        'file': '/eos/user/t/tharte/Analysis_data/predictions/spanet_hh4b_5jets_300_ptreg_loose_s100_btag_wp.h5',
        'true': '5_jets_pt_true_wp_allklambda',
        'label': 'SPANet btag WP',
        'color': 'orange',
    },
    ...
}
```

and then add the corresponding item in the `true_dict` (if not already present)

```python
#e.g.
true_dict = {
    ...
    "5_jets_pt_true_wp_allklambda": {
        "name": "/eos/user/t/tharte/Analysis_data/spanet_samples/loose_MC_postEE_btagWP/output_JetGood_test.h5",
        "klambda": "postEE",
    },
    ...
}
```

> [!IMPORTANT]
> When evaluating the performance of a model trained on a file where the jet pT was flattened, remember to put here the files where the pT is not flattened for both the prediction and true files!

And then in the target folder, you can run this inside the singularity to plot the efficiency for different configurations.

```bash
#Enter the singularity
spanet_singularity

# Activate the virtual environment
source spanet_env/bin/activate

cd HH4b_SPANet

# plot the efficiency as a function of k-lambda and plot the Higgs mass histograms
python utils/performance/efficiency_studies.py -pd <plot_dir> -k [-conf <relative_path_to_conf>] [--histo-mass]

# Alternatively just run on the data samples, to analyse the mass sculpting:
python utils/performance/efficiency_studies.py -pd <plot_dir> -d --histo-mass

# To only on ggF events (if the file has a mixture of ggF and VBF events where the class indicating the VBF is 1):
python3 utils/performance/efficiency_studies.py -pd <plot_dir> -c 0 -k

## VBF configurations ##

# To compute the efficiency also for vbf jets on actual vbf events (if the file has a mixture of ggF and VBF events where the class indicating the VBF is 1):
python utils/performance/efficiency_studies.py -pd <plot_dir> --vbf -c 1 -conf utils/performance/efficiency_configuration_vbf_ggf.py  -k

# compute only vbf pairing (ignore higgs pairing) for vbf events 
python utils/performance/efficiency_studies.py -pd <plot_dir> --vbf -c 1 -ih -conf utils/performance/efficiency_configuration_vbf_ggf.py  -k

# compute only vbf pairing (ignore higgs pairing) for vbf events with the vbf preselection  (mjj>400 and delta eta<3.5)
python utils/performance/efficiency_studies.py -pd <plot_dir> --vbf -c 1 -ih -r vbf_presel  -conf utils/performance/efficiency_configuration_vbf_ggf.py  -k
 
# compute only vbf pairing (ignore higgs pairing) for vbf events with the vbf jets requirement (ask just that there are additional jets but w/o kin cuts)
python utils/performance/efficiency_studies.py -pd <plot_dir> --vbf -c 1 -ih -r vbf_no_kin_cuts  -conf utils/performance/efficiency_configuration_vbf_ggf.py  -k

# run Higgs pairing (without VBF pairing) on ggF events
python utils/performance/efficiency_studies.py -pd <plot_dir>  -c 0 -conf utils/performance/efficiency_configuration_vbf_ggf.py --histo-mass  -k

# run Higgs pairing (without VBF pairing) on VBF events (-vl labels the points
# with the couplings of the VBF samples, as --vbf does)
python utils/performance/efficiency_studies.py -pd <plot_dir>  -c 1 -vl -conf utils/performance/efficiency_configuration_vbf_ggf.py --histo-mass  -k

# run Higgs pairing (without VBF pairing) on ggF+VBF events
python utils/performance/efficiency_studies.py -pd <plot_dir>  -conf utils/performance/efficiency_configuration_vbf_ggf.py --histo-mass  -k

## ZZ and ZH ##

# the efficiency on the ZZ events (class 2) and on the ZH events (class 3),
# each on its own (only a few test files hold them; the script stops with
# 'MISSING SAMPLES' when they are not there, which is the expected answer for
# most trainings)
python3 utils/performance/efficiency_studies.py -pd <plot_dir>/HiggsEff_ZZ_inclusive -conf <configuration> -c 2 -r inclusive -k
python3 utils/performance/efficiency_studies.py -pd <plot_dir>/HiggsEff_ZH_inclusive -conf <configuration> -c 3 -r inclusive -k

# ... and with the k of each process in the Run 2 pairing
python3 utils/performance/efficiency_studies.py -pd <plot_dir>/HiggsEff_ZZ_inclusive -conf <configuration> -c 2 -r inclusive -k --process-k
python3 utils/performance/efficiency_studies.py -pd <plot_dir>/HiggsEff_ZH_inclusive -conf <configuration> -c 3 -r inclusive -k --process-k

```

With `-k` the script writes, for every model of the configuration and for the
Run 2 method, one point per $\kappa_{2V}$ dataset:

| plot | what it shows |
|---|---|
| `eff_fully_matched_allklambda` | the pairing efficiency on the fully matched events, $\varepsilon$ |
| `tot_eff_fully_matched_allklambda` | the same, times the fraction of fully matched events, $\varepsilon^{tot}$ |
| `frac_fully_matched_allklambda` | that fraction itself, i.e. how many events can be paired correctly at all |

The three are made from the same configuration, with the same labels and
colors, so they can be read side by side: the last one is the ceiling the
first one is measured against.

#### The k of the Run 2 pairing

The Run 2 method pairs the jets by the distance
$|m_1 - k\,m_2| / \sqrt{1 + k^2}$ of the two candidates, ordered by pt.  Every
event is paired with the k of HH, 1.04, unless `--process-k` is given: then the
k depends on what the event is:

| | HH | ZZ | ZH | HZ |
|---|---|---|---|---|
| k | 1.04 | 1.02 | 0.76 | 1.40 |

`ZH` and `HZ` are the same process seen twice: the event is `HZ` when the
**leading** pt candidate is the heavier one (the Higgs) and `ZH` when the
**subleading** one is, so that choice is made per event and per candidate
pair, from the masses themselves.

Which process an event is cannot be told from the jets, so it is read off the
class written in the h5 file, through `CLASS_PROCESS_DICT` at the top of
`utils/performance/efficiency_functions.py`:

```python
CLASS_PROCESS_DICT = {
    0: "HH",  # ggF HH
    1: "HH",  # VBF HH
    2: "ZZ",
    3: "ZH",
}
```

Edit it when a sample numbers its classes differently. A class that is not in
there, and a file with no class at all, is paired as HH with k = 1.04, which
is also what every event gets without `--process-k`. The k values themselves
are `RUN2_K_VALUES` in the same file.

When the two smallest distances differ by less than 30 GeV, the one of these
two pairings with the highest candidate pt is chosen instead. Which pt is set by
`RUN2_PT_IN_HH_FRAME` in the same file: `False` (default) the highest lab-frame
pt of the two candidates, `True` the pt of the candidates in the HH rest frame
(as in HIG-20-005).

> [!TIP]
> To pass the configuration with the input files for the efficiency computation through the argument `-conf`, use the relative path from where you are executing the script.
>
> - ggF analysis: `HH4b_SPANet/utils/performance/efficiency_configuration.py`
> - VBF vs ggF analysis: `HH4b_SPANet/utils/performance/efficiency_configuration_vbf_ggf.py`

### ROC curve

To plot the ROC of a signal/background classifier you can use the following command. The configuration to decide what to plot is the same as for the efficiency scirpts.

```bash
# Activate the virtual environment
source spanet_env/bin/activate

cd HH4b_SPANet

python3 utils/roccurves/ROC_plots.py -pd <plot_dir> -conf  utils/roccurves/roc_configuration_vbfggf.py [--no-weights] [--region <region>]

# e.g. for VBF
python3 utils/roccurves/ROC_plots.py -pd <plot_dir> -conf  utils/roccurves/roc_configuration_vbfggf.py -r vbf_no_kin_cuts

# the same in the signal region (RHH < 30 GeV) as well; reads INPUTS/HiggsLeading
# and INPUTS/HiggsSubLeading, and leaves out the models whose files lack them
python3 utils/roccurves/ROC_plots.py -pd <plot_dir> -conf  utils/roccurves/roc_configuration_vbfggf.py -r signal_region_vbf_no_kin_cuts
python3 utils/roccurves/ROC_plots.py -pd <plot_dir> -conf  utils/roccurves/roc_configuration_vbfggf.py -r signal_region_vbf_presel
```

The classes are named, in the legends and in the names of the output directories and files, after the class labels:
from `--class-labels` (`-cl`) if given, which overrides everything for every model; else from the `class_labels` list of the model entry of the configuration; else from the `class_labels` attribute of the h5 files written by `coffea_to_h5_direct.py`; else they are called `class 0`, `class 1`, ...

```bash
python3 utils/roccurves/ROC_plots.py -pd <plot_dir> -conf <configuration> -cl GluGlu VBF QCD
```

Regions can be combined by joining them with `_`: `signal_region_vbf_presel`
is the VBF preselection *and* the signal region.

#### AUC per signal sample

`utils/roccurves/auc_per_sample.py` prints the AUC of each signal sample (one per value of `INPUTS/Event/kl`; for VBF this is C2V) against the background with a given kl (default SM ggF, kl=1), for one or more prediction files of the same test file, side by side. Useful to see whether a model is biased towards the samples that dominate the training weights.
The prediction files must have the same events as the test file: the number of events is always checked, and the event numbers (`INPUTS/Event/event`) are compared when present.
With `--plot-dir`, the per-sample AUCs are also plotted with `HEPPlotter` as a function of the signal kl (C2V), one graph per prediction file.

```bash
python3 utils/roccurves/auc_per_sample.py -t <test.h5> -p <predict_A.h5> <predict_B.h5> -l modelA modelB [--bkg-kl 1|all] [--weighted] [--plot-dir <dir>]
```

## Automated pipeline with law

All the steps above -- converting the coffea files into SPANet inputs and
copying them to EOS, submitting the training, computing the predictions,
plotting the training metrics, registering the model in the performance
configurations, producing the efficiency and ROC plots and exporting the
trained model to ONNX -- are chained together with
[law](https://github.com/riga/law). Every step declares its
outputs, so only what is missing is executed: running the pipeline on a model
that is already trained starts directly with the predictions.

The chain spans the two machines it always did: the conversion runs where the
coffea files are, the training and the performance run on lxplus.

```bash
# on the machine holding the coffea files, in the analysis environment
export SPANET_COFFEA_BASE="/work/${USER}/out_hh4b"
export SPANET_REMOTE_HOST="<cern user>@lxplus.cern.ch"
source setup_law.sh

# convert output_all.coffea into the h5 inputs and rsync them to EOS; the
# dataset is described by a YAML file next to its coffea file, copied from
# law_tasks/dataset_template.yaml
law run hh4b.Dataset --dataset-config <coffea dir>/dataset.yaml

# law_tasks/datasets.yaml, which describes several datasets by name, still works
law run hh4b.Dataset --dataset vbf_ggf_all_klambda_dnnvars_nokincut_higgsglobal

# a dataset needs no file at all
law run hh4b.Dataset --dataset my_study --coffea-dir VBF/out_my_study \
    --output-prefix My_Study_ --regions "my_region my_region" --remote-dir vbf/out_my_study

# the weights are written as they come out of coffea; -n divides them by
# sum_genweights, -bw class balances the classes (note the '=', without it
# the leading dash is read as a law option)
law run hh4b.Dataset --dataset-config <coffea dir>/dataset.yaml --convert-args="-n"
```

The summary prints the `training_file` path to put into the options file. From
there on, everything runs on lxplus:

```bash
# once per session, inside the virtual environment and outside the singularity
source setup_law.sh

# train (or reuse the training), predict and produce every performance plot
law run hh4b.Performance \
    --options-file options_files/HH4b/vbf_ggf/hh4b_pairing_vbf_ggf_all_Klambda_VBFPairing_JetHiggsGlobal_DNNVars_VBFNoKinCut_ClassLoss7.json \
    --seed 100

# what is done and what is missing
law run hh4b.Performance --options-file <options_file> --print-status -1

# single steps
law run hh4b.Predict --options-file <options_file>
law run hh4b.EfficiencyPlots --options-file <options_file>
law run hh4b.RocPlot --options-file <options_file> --plot-name vbf_presel
law run hh4b.ExportModel --options-file <options_file>
```

The trained model is exported to ONNX as well, into the training directory as
`<model>.onnx`, and copied back to the machine the
coffea files came from when `onnx_host`/`onnx_remote_dir` are configured in
`law.cfg` -- an rsync from lxplus outwards, like the one that brought the
inputs in (otherwise the model stays on EOS and the run prints the command it
would have run).
`--onnx-file` names the file, `--export no` skips the step; see
[The ONNX model, and the way back](law_tasks/README.md#the-onnx-model-and-the-way-back).

Everything a training produces lands in one directory, named after the day it
was started and the options file, under the area served by the CERN website so
that it can be read in a browser:

```
/eos/user/x/xyz/php-plots/SPANet_studies/training_outputs/2026-01-15_out_<model>/out_seed_trainings_100/
    version_0/            checkpoints, prediction and training metric plots
    configs/              the generated efficiency/ROC configurations, the journal
    efficiency_plots/     the efficiency plots
    roc_plots/            the ROC plots
    law/                  the markers law reads
```

`web_base` and `output_base` in `law.cfg` (`$SPANET_WEB_BASE`, `$SPANET_OUT_DIR`)
move that base; a training that is already there keeps its own date, whatever
today is, and the layouts used before are still found. See
[Everything of a training in one directory](law_tasks/README.md#everything-of-a-training-in-one-directory).

The test file, the prediction name, the `true_dict` key, the label, the color
and the plot directories are derived from the options file with the
conventions used so far, and each of them can be overridden on the command
line.

The efficiency and ROC plots are the entries of the `[efficiency_plots]` and
`[roc_plots]` sections of `law.cfg`, each with its own region; `--region
<name>` (e.g. `inclusive` for no selection) replaces it for a run and keeps
those plots apart from the configured ones.

`--test-file <other file>` evaluates a model that is already trained on
another sample: the training is reused, the training metric plots are not
redone, and the predictions, the configurations and the plots of that
evaluation are kept apart from the ones of the model's own test file.
`--output-dir` points the whole chain at a training directory that does not
follow the naming convention at all.

A finished result is never redone by accident, and a task that would write
next to files it does not own stops and names them instead. `--overwrite`
reruns the task it is given and every step below it -- the conversion, a new
training in a new `version_N` and its prediction included; `--overwrite-plots`
does the same but keeps the data, redoing only the configurations and the
plots.

Results of a training that has been replaced by a newer one are redone on
their own: the configurations and the plots record the `version_N` they were
made from. Which files each flag replaces is spelled out in
[What is overwritten, and when](law_tasks/README.md#what-is-overwritten-and-when).

The performance configurations tracked in git are not modified: a
configuration importing them and adding the new model is generated per model
(add `--update-base-config` to also append the entries to the tracked files).

Which ones are extended has to be said, there is no default for them:

```bash
export SPANET_EFF_BASE_CONFIG="utils/performance/efficiency_configuration_vbf_ggf.py"
export SPANET_ROC_BASE_CONFIG="utils/roccurves/roc_configuration_vbf_ggf.py"
```

(or `eff_base_config` / `roc_base_config` in `law.cfg`; a relative path is
read from the repository).

The `event_info_file` of the model fills those entries in -- the jet
collections, the index offsets, the resonance set and whether the prediction
holds the Higgs and the VBF pairing -- and decides which plots are made at
all: an efficiency whose resonance the event file does not define is switched
off, a plot left with nothing to compute is not made, and the ROC curves are
drawn only for a model that classifies something.

What a run did is kept in a `journal/<run>` directory next to what it
produced -- for a conversion next to its h5 files, for a model next to its
generated configurations in `<training dir>/configs/journal/`. It holds
`run.log`, everything the run printed, `run.jsonl`, one JSON line per step and
per bash command, and the output of each command in a file of its own. The
condor `.out`, `.err` and `.log` of a training land in the training directory,
next to its `version_N`.

The EOS areas shared inside the group are `extra_binds` in `law.cfg`, bound
both in the container of the tasks and in the one of the training jobs.

Paths are taken from `law.cfg`, from the environment (`SPANET_MAIN_DIR`,
`SPANET_ENV_DIR`, `SPANET_OUT_DIR`, `SPANET_COFFEA_BASE`, `SPANET_REMOTE_HOST`,
`SPANET_REMOTE_INPUT_DIR`, `SPANET_WEB_BASE`, `SPANET_ONNX_DIR`, ...) or, as a last resort, from generic `$USER`
based defaults, so no path has to be edited to use the pipeline.

The full documentation is in [`law_tasks/README.md`](law_tasks/README.md).
