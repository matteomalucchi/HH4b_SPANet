"""Generate ROC curves to compare performance of different classifiers."""

import argparse
import logging
import os
import re
import sys

import h5py
import mplhep as hep
import numpy as np
import vector
from hist import Hist
from sklearn.metrics import (
    average_precision_score,
    precision_recall_curve,
    roc_auc_score,
    roc_curve,
)

vector.register_numba()
vector.register_awkward()

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
import helpers
from utils_configs.plot.HEPPlotter import HEPPlotter
from utils_configs.plot.weighted_quantile import weighted_quantile

#: what the script prints, and the code it exits with, when no model has the
#: inputs the region needs; the law task hh4b.RocPlot reports the plot as not
#: made (utils/performance/efficiency_functions.py holds the same two values)
MISSING_SAMPLES_MESSAGE = "MISSING SAMPLES"
MISSING_SAMPLES_EXIT = 3

# CMS colour palette of mplhep: the first colour is used for the background
# and the second one for the signal, consistently in all the plotting scripts
CMS_COLORS = [cycle["color"] for cycle in hep.style.CMS["axes.prop_cycle"]]
BKG_COLOR = CMS_COLORS[0]
SIG_COLOR = CMS_COLORS[1]

#: attribute of the h5 file written by coffea_to_h5_direct.py holding the class
#: labels: the label at position i is the process of class i
CLASS_LABELS_ATTR = "class_labels"

#: if True, the signal efficiency and background rejection of the score cut are
#: computed wrt the number of events before the region mask (events outside the
#: region count as not passing); if False, they are computed wrt the events in
#: the region only
EFFICIENCY_WRT_PRE_REGION = True

parser = argparse.ArgumentParser()
parser.add_argument("-l", "--title", type=str, default="", help="Title of the plot")
parser.add_argument(
    "-pd",
    "--plot-dir",
    default="./ROC_plots",
    help="Directory to save the plots",
)
parser.add_argument(
    "-cut",
    "--fpr-cutoff",
    default=1e-2,
    help="In zoomed version, cutoff in fpr for AUC calculation",
)
parser.add_argument(
    "-nw",
    "--no-weights",
    action="store_true",
    default=False,
    help="Compute the ROC without weights",
)
parser.add_argument(
    "-r",
    "--region",
    default="inclusive",
    help="define evaluation region. If 'inclusive' no cuts are applied",
)
parser.add_argument(
    "-conf",
    "--configuration",
    default=None,
    help="Configuration with the models to consider",
)
parser.add_argument(
    "-s",
    "--sig-efficiency",
    type=float,
    default=0.8,
    help="Signal efficiency to compute and print in the histogram (default: 0.8).",
)
parser.add_argument(
    "-klb",
    "--kl-background",
    nargs="+",
    default=["all", "1"],
    help="Background kl values to plot. Use 'all' for the inclusive plot, numbers for specific kl values, or 'full' to plot every available kl (default: all 1).",
)
parser.add_argument(
    "-kls",
    "--kl-signal",
    nargs="+",
    default=["all", "1"],
    help="Signal kl values to plot. Use 'all' for the inclusive plot, numbers for specific kl values, or 'full' to plot every available kl (default: all 1).",
)
parser.add_argument(
    "-cl",
    "--class-labels",
    nargs="+",
    default=None,
    help="Labels of the classes, the label at position i being the name of class i. "
    "They override, for every model, the 'class_labels' of the model entry of the "
    "configuration and the class labels saved in the h5 files. Without any of them "
    "the classes are called 'class 0', 'class 1', ...",
)
args = parser.parse_args()


os.makedirs(args.plot_dir, exist_ok=True)
helpers.setup_logging(args.plot_dir)
logger = logging.getLogger(__name__)


if args.configuration:
    config = helpers.import_module_from_path(args.configuration)
    logger.info(f"Imported configuration: {config}")
    spanet_dict = config.spanet_dict
    true_dict = config.true_dict
    roc_dict = config.roc_dict
else:
    # from efficiency_configuration_cutscomparison import run2_dataset_DATA, run2_dataset_MC, spanet_dict, true_dict
    from roc_configuration import (
        roc_dict,
        spanet_dict,
        true_dict,
    )
helpers.wrap_labels(spanet_dict)


def asimov_significance(s, b, s_err, b_err):
    """Poisson (Asimov) discovery significance Z = sqrt(2((s+b)ln(1+s/b) - s)),
    valid also for low counts, with the uncertainty propagated from s and b."""
    if b <= 0 or s < 0:
        return float("nan"), float("nan")
    log_term = np.log1p(s / b)
    z = np.sqrt(max(2 * ((s + b) * log_term - s), 0.0))
    if z == 0:
        return 0.0, float("nan")
    dz_ds = log_term / z
    dz_db = (log_term - s / b) / z
    z_err = np.sqrt((dz_ds * s_err) ** 2 + (dz_db * b_err) ** 2)
    return z, z_err


PM_LATEX = " $\\pm$ "


def format_val_err(val, err, sig_digits=2, pm=" +- "):
    """Format value and uncertainty with the same decimal place, fixed by
    ``sig_digits`` significant digits on the uncertainty."""
    if not np.isfinite(err) or err <= 0:
        return f"{val:.3g}{pm}{err:.3g}"
    decimals = max(sig_digits - 1 - int(np.floor(np.log10(err))), 0)
    return f"{val:.{decimals}f}{pm}{err:.{decimals}f}"


def my_roc_auc(
    classes: np.ndarray, predictions: np.ndarray, sample_weight: np.ndarray = None
) -> float:
    """Calculating ROC AUC score as the probability of correct ordering
    """
    # based on https://github.com/SiLiKhon/my_roc_auc/blob/master/my_roc_auc.py

    if sample_weight is None:
        sample_weight = np.ones_like(predictions)

    assert len(classes) == len(predictions) == len(sample_weight)
    assert classes.ndim == predictions.ndim == sample_weight.ndim == 1
    class0, class1 = sorted(np.unique(classes))

    data = np.empty(
        shape=len(classes),
        dtype=[
            ("c", classes.dtype),
            ("p", predictions.dtype),
            ("w", sample_weight.dtype),
        ],
    )
    data["c"], data["p"], data["w"] = classes, predictions, sample_weight

    data = data[np.argsort(data["c"])]
    data = data[
        np.argsort(data["p"], kind="mergesort")
    ]  # here we're relying on stability as we need class orders preserved

    correction = 0.0
    # mask1 - bool mask to highlight collision areas
    # mask2 - bool mask with collision areas' start points
    mask1 = np.empty(len(data), dtype=bool)
    mask2 = np.empty(len(data), dtype=bool)
    mask1[0] = mask2[-1] = False
    mask1[1:] = data["p"][1:] == data["p"][:-1]
    if mask1.any():
        mask2[:-1] = ~mask1[:-1] & mask1[1:]
        mask1[:-1] |= mask1[1:]
        (ids,) = mask2.nonzero()
        correction = (
            sum(
                [
                    ((dsplit["c"] == class0) * dsplit["w"] * msplit).sum()
                    * ((dsplit["c"] == class1) * dsplit["w"] * msplit).sum()
                    for dsplit, msplit in zip(np.split(data, ids), np.split(mask1, ids))
                ]
            )
            * 0.5
        )

    weights_0 = data["w"] * (data["c"] == class0)
    weights_1 = data["w"] * (data["c"] == class1)
    cumsum_0 = weights_0.cumsum()

    return ((cumsum_0 * weights_1).sum() - correction) / (
        weights_1.sum() * cumsum_0[-1]
    )


def roc_curve_compare_weights(class_dict, roc_values_dict, plot_dir, fpr_cutoff, no_weights, kl, roc_info_dict, kl_bkg="all"):
    """Plot precision/recall curve from a dictionary fed into this function."""
    kl_string = kl if type(kl) == str else f"{kl:.2f}"
    kl_tag = kl_string.replace("-", "m").replace(".", "p")
    kl_bkg_string = kl_bkg if type(kl_bkg) == str else f"{kl_bkg:.2f}"
    logger.info(f"Plotting roc curves for signal kl = {kl_string}, background kl = {kl_bkg_string} ...")

    assert 1e-6 < fpr_cutoff < 1e-1

    series = {}

    for model_name, sub_dict in class_dict.items():
        spanet_class = sub_dict["spanet_class"]
        true_class = sub_dict["true_class"]
        weights = sub_dict["weights"]

        if no_weights:
            fpr, tpr, threshold = roc_curve(true_class, spanet_class)
            auc_score = my_roc_auc(true_class, spanet_class)
            # auc_score = roc_auc_score(true_class, spanet_class)
        else:
            fpr, tpr, threshold = roc_curve(
                true_class, spanet_class, sample_weight=weights
            )
            auc_score = my_roc_auc(true_class, spanet_class, weights)
            # auc_score = roc_auc_score(true_class, spanet_class, sample_weight=weights)

        # compute the auc for the zoomed roc curve
        # fpr_zoom = fpr[fpr <= fpr_cutoff]
        # tpr_zoom = tpr[: len(fpr_zoom)]
        # auc_score_zoom = auc(fpr_zoom, tpr_zoom)
        # auc_score = auc(fpr, tpr)

        name = f"{sub_dict['label']} | AUC={auc_score:.3f}"

        series[name] = {
            "data": {"x": [tpr, None], "y": [fpr, None]},
            "style": {"color": sub_dict["color"], "linestyle": "-", "markersize": 0},
        }
        roc_info_dict[f"tpr_kl_{kl_string}_{model_name}"] = tpr
        roc_info_dict[f"fpr_kl_{kl_string}_{model_name}"] = fpr

    for model_name, sub_dict in roc_values_dict.items():
        if kl not in sub_dict:
            continue

        tpr_fpr_dict = sub_dict[kl]

        tpr = tpr_fpr_dict[f"tpr_kl_{kl}"]
        fpr = tpr_fpr_dict[f"fpr_kl_{kl}"]

        name = tpr_fpr_dict["label"]

        series[name] = {
            "data": {"x": [tpr, None], "y": [fpr, None]},
            "style": {"color": tpr_fpr_dict["color"], "linestyle": "-", "markersize": 0},
        }

    if series != {}:
        os.makedirs(f"{plot_dir}/roc_curves/sig_kl_{kl_tag}", exist_ok=True)
        for log in [False, True]:
            for zoom in [True, False]:
                (
                    HEPPlotter("CMS")
                    .set_output(
                        f"{plot_dir}/roc_curves/sig_kl_{kl_tag}/ROC_curve_sig_kl_{kl_tag}{'_zoomed' if zoom else ''}{'_log' if log else ''}"
                    )
                    .set_data(series, plot_type="graph")
                    .set_labels(
                        xlabel="True positive rate",
                        ylabel="False positive rate",
                    )
                    .set_options(
                        legend_font_size=16,
                        xlim_left_value=0,
                        xlim_right_value=0.4 if zoom else 0,
                        ylim_bottom_value=1e-6,
                        ylim_top_value=1e-1 if zoom else 1,
                        y_log=True if log else False,
                        legend=True,
                        grid=True,
                    )
                    .set_plot_config(
                        cmstext="Private"
                    )
                    .add_annotation(0.03, 0.97, f"Region: {args.region}", ha="left", va="top", fontsize=14)
                    .add_annotation(0.03, 0.91, rf"sig $\kappa_\lambda$ = {kl_string}", ha="left", va="top", fontsize=14)
                    .add_annotation(0.03, 0.85, rf"bkg $\kappa_\lambda$ = {kl_bkg_string}", ha="left", va="top", fontsize=14)
                    .run()
                )


def precision_recall_curve_function(class_dict, plot_dir, no_weights, kl, kl_bkg="all"):
    """Plot precision/recall curve from a dictionary fed into this function."""
    kl_string = kl if type(kl) == str else f"{kl:.2f}"
    kl_tag = kl_string.replace("-", "m").replace(".", "p")
    kl_bkg_string = kl_bkg if type(kl_bkg) == str else f"{kl_bkg:.2f}"
    logger.info(f"Plotting precision-recall curves for signal kl = {kl_string}, background kl = {kl_bkg_string} ...")

    series = {}

    for model_name, sub_dict in class_dict.items():
        spanet_class = sub_dict["spanet_class"]
        weights = sub_dict["weights"]
        true_class = sub_dict["true_class"]

        if no_weights:
            precision, recall, threshold = precision_recall_curve(
                true_class, spanet_class
            )
            ap_score = average_precision_score(true_class, spanet_class)

        else:
            precision, recall, threshold = precision_recall_curve(
                true_class, spanet_class, sample_weight=weights
            )
            ap_score = average_precision_score(
                true_class, spanet_class, sample_weight=weights
            )

        label = f"{sub_dict['label']} | AP={ap_score:.3f}"

        series[label] = {
            "data": {"x": [recall, None], "y": [precision, None]},
            "style": {"color": sub_dict["color"], "linestyle": "-", "markersize": 0},
        }

    if series != {}:
        os.makedirs(f"{plot_dir}/precision_recall_curve/sig_kl_{kl_tag}", exist_ok=True)
        for log in [False, True]:
            (
                HEPPlotter("CMS")
                .set_output(
                    f"{plot_dir}/precision_recall_curve/sig_kl_{kl_tag}/precision_recall_curve_sig_kl_{kl_tag}{'_log' if log else ''}"
                )
                .set_data(series, plot_type="graph")
                .set_labels(
                    xlabel="Recall",
                    ylabel="Precision",
                )
                .set_options(
                    legend_font_size=16,
                    xlim_left_value=0,
                    xlim_right_value=1,
                    ylim_bottom_value=1e-6,
                    ylim_top_value=1,
                    y_log=True if log else False,
                    legend=True,
                    grid=True,
                )
                .set_plot_config(
                    cmstext="Private"
                )
                .add_annotation(0.03, 0.97, f"Region: {args.region}", ha="left", va="top", fontsize=14)
                .add_annotation(0.03, 0.91, rf"sig $\kappa_\lambda$ = {kl_string}", ha="left", va="top", fontsize=14)
                .add_annotation(0.03, 0.85, rf"bkg $\kappa_\lambda$ = {kl_bkg_string}", ha="left", va="top", fontsize=14)
                .run()
            )


def signal_background_hist(class_dict, plot_dir, no_weights, kl, kl_bkg="all"):
    """Plot background/signal histogram from a dictionary fed into this function."""
    kl_string = kl if type(kl) == str else f"{kl:.2f}"
    kl_tag = kl_string.replace("-", "m").replace(".", "p")
    kl_bkg_string = kl_bkg if type(kl_bkg) == str else f"{kl_bkg:.2f}"
    logger.info(f"Plotting score histogram for signal kl = {kl_string}, background kl = {kl_bkg_string}...")

    series_all_models = {}

    for model_name, sub_dict in class_dict.items():
        spanet_class = sub_dict["spanet_class"]
        true_class = sub_dict["true_class"]
        weights = sub_dict["weights"]
        label = sub_dict["label"]
        # names of the signal (true class 1) and background (true class 0) in
        # the legend: a binary model has the class labels of its classes 1 and
        # 0, a pair of classes of a multiclass model the labels of the pair
        sig_label = sub_dict.get("sig_label", class_label(sub_dict, 1))
        bkg_label = sub_dict.get("bkg_label", class_label(sub_dict, 0))

        mask_background = true_class == 0

        if no_weights:
            weights_bkg = None
            weights_sig = None
        else:
            weights_bkg = weights[mask_background]
            weights_sig = weights[~mask_background]

        # Calculating a percentile of the background
        bkg_scores = spanet_class[mask_background]
        sig_scores = spanet_class[~mask_background]

        # denominators of the efficiencies: the events in the region, or the
        # events before the region mask (those outside the region fail)
        if EFFICIENCY_WRT_PRE_REGION:
            true_class_pre = sub_dict["pre_region"]["true_class"]
            weights_pre = sub_dict["pre_region"]["weights"]
            mask_background_pre = true_class_pre == 0
            if no_weights:
                n_sig_tot = np.sum(~mask_background_pre)
                n_bkg_tot = np.sum(mask_background_pre)
            else:
                n_sig_tot = weights_pre[~mask_background_pre].sum()
                n_bkg_tot = weights_pre[mask_background_pre].sum()
            logger.info(
                "Efficiencies computed wrt the events before the region mask "
                f"(sig: {n_sig_tot:.2f}, bkg: {n_bkg_tot:.2f})"
            )
        else:
            n_sig_tot = len(sig_scores) if no_weights else weights_sig.sum()
            n_bkg_tot = len(bkg_scores) if no_weights else weights_bkg.sum()
            logger.info("Efficiencies computed wrt the events in the region")

        # fraction of the region signal the cut must keep to reach the target
        # signal efficiency wrt the chosen denominator
        n_sig_region = len(sig_scores) if no_weights else weights_sig.sum()
        sig_eff_region_target = args.sig_efficiency * n_sig_tot / n_sig_region
        if sig_eff_region_target > 1:
            logger.warning(
                f"Target signal efficiency of {args.sig_efficiency*100:.4g}% is not "
                f"reachable: the region keeps only {n_sig_region / n_sig_tot * 100:.2f}% "
                "of the signal. No cut on the score is applied"
            )
            sig_eff_region_target = 1

        if no_weights:
            logger.info("Computing the histogram without weights")
            if sig_eff_region_target == 1:
                cut = np.nextafter(sig_scores.min(), -np.inf)
            else:
                cut = np.quantile(sig_scores, 1 - sig_eff_region_target)
            # events above the score cut
            mask_signal_cut = sig_scores > cut
            mask_bkg_cut = bkg_scores > cut
            n_sig_pass = mask_signal_cut.sum()
            n_bkg_pass = mask_bkg_cut.sum()
            n_sig_pass_err = np.sqrt(n_sig_pass)
            n_bkg_pass_err = np.sqrt(n_bkg_pass)
        else:
            logger.info("Computing the histogram with weights")
            if sig_eff_region_target == 1:
                cut = float(np.nextafter(sig_scores.min(), -np.inf))
            else:
                cut = float(np.ravel(weighted_quantile(sig_scores, 1 - sig_eff_region_target, weights=weights_sig))[0])

            mask_signal_cut = sig_scores > cut
            n_sig_pass = weights_sig[mask_signal_cut].sum()
            n_sig_pass_err = np.sqrt((weights_sig[mask_signal_cut] ** 2).sum())

            mask_bkg_cut = bkg_scores > cut
            n_bkg_pass = weights_bkg[mask_bkg_cut].sum()
            n_bkg_pass_err = np.sqrt((weights_bkg[mask_bkg_cut] ** 2).sum())

        sig_eff = n_sig_pass / n_sig_tot
        bkg_rej = 1 - n_bkg_pass / n_bkg_tot

        # Poisson (Asimov) significance with propagated statistical uncertainty
        signif, signif_err = asimov_significance(n_sig_pass, n_bkg_pass, n_sig_pass_err, n_bkg_pass_err)

        logger.info("=============")
        logger.info(f"For model {model_name} with signal kl = {kl_string} and background kl = {kl_bkg_string}:")
        logger.info(f"Found score cut at: {cut:.4f} for target signal efficiency of {args.sig_efficiency*100:.4g}%")
        logger.info(f"Signal efficiency at this point is: {sig_eff * 100:.2f}% ")
        logger.info(f"Background rejection at this point is: {bkg_rej * 100:.2f}% ")
        logger.info(f"Number of signal events above the cut (sum of weights): {format_val_err(n_sig_pass, n_sig_pass_err)}")
        logger.info(f"Number of background events above the cut (sum of weights): {format_val_err(n_bkg_pass, n_bkg_pass_err)}")
        logger.info(f"Asimov significance sqrt(2((S+B)ln(1+S/B)-S)) at this point is: {format_val_err(signif, signif_err)}")
        logger.info("=============")

        hist_bkg = Hist.new.Regular(
            50, 0, 1, name="SPANet Classification Score", flow=False
        ).Weight()
        hist_bkg.fill(spanet_class[mask_background], weight=weights_bkg) # / (weights_bkg.sum() * hist_bkg.axes[0].widths[0]) if weights_bkg is not None else None)

        hist_sig = Hist.new.Regular(
            50, 0, 1, name="SPANet Classification Score", flow=False
        ).Weight()
        hist_sig.fill(spanet_class[~mask_background], weight=weights_sig) # / (weights_sig.sum() * hist_sig.axes[0].widths[0]) if weights_sig is not None else None)

        series = {
            f"Background ({bkg_label})": {
                "data": hist_bkg,
                "style": {
                    "histtype": "step",
                    "alpha": 0.5,
                    "weights": weights_bkg,
                    "color": BKG_COLOR,
                },
            },
            f"Signal ({sig_label})": {
                "data": hist_sig,
                "style": {
                    "histtype": "step",
                    "alpha": 0.5,
                    "weights": weights_sig,
                    "color": SIG_COLOR,
                },
            },
        }

        series_all_models.update(series)

        if series != {}:
            os.makedirs(f"{plot_dir}/background_signal_hist/{model_name}/sig_kl_{kl_tag}", exist_ok=True)
            for log in [False, True]:
                histplot = (
                    HEPPlotter("CMS")
                    .set_output(
                        f"{plot_dir}/background_signal_hist/{model_name}/sig_kl_{kl_tag}/background_signal_hist_{model_name}_sig_kl_{kl_tag}{'_log' if log else ''}"
                    )
                    .set_data(series)
                    .set_labels(
                        xlabel=f"{label} - Class Score",
                        ylabel="Normalized Counts",
                        xlabel_fontsize=16,
                        ylabel_fontsize=16,
                    )
                    .set_options(
                        normalize_1d_histo=True,
                        legend_font_size=20,
                        y_log=True if log else False,
                        legend=True,
                        legend_loc="upper left",
                        grid=True,
                        ylim_bottom_value=1e-4 if log else 0.0,
                        ylim_top_value=10 if log else 0.3,
                        # ylim_top_factor=2,
                    )
                    .set_plot_config(
                        figsize=[13, 13],
                        cmstext="Private"
                    )
                )
                histplot.add_line(
                    orientation="v",
                    x=cut,
                    color="grey",
                    linestyle="--",
                    label=(
                        f"Sig efficiency = {sig_eff :.2f}\n"
                        f"Bkg rejection = {bkg_rej:.2f}\n"
                        f"SPANet score cut = {cut:.2f}\n"
                        f"N sig events = {format_val_err(n_sig_pass, n_sig_pass_err, pm=PM_LATEX)}\n"
                        f"N bkg events = {format_val_err(n_bkg_pass, n_bkg_pass_err, pm=PM_LATEX)}\n"
                        f"$Z_{{A}}$ = {format_val_err(signif, signif_err, pm=PM_LATEX)}"
                    ),
                )  # 0 and 1 should not have a particular effect. its just to have two points on the line
                histplot.add_annotation(0.6, 0.95, f"Region: {args.region}", ha="left", va="center", fontsize=20)
                histplot.add_annotation(0.6, 0.90, rf"sig $\kappa_\lambda$ = {kl_string}", ha="left", va="center", fontsize=20, color=SIG_COLOR)
                histplot.add_annotation(0.6, 0.85, rf"bkg $\kappa_\lambda$ = {kl_bkg_string}", ha="left", va="center", fontsize=20, color=BKG_COLOR)
                histplot.run()

    if len(series_all_models) > 2:  # to avoid plotting the combined plot with all the models if there's only one model
        os.makedirs(f"{plot_dir}/background_signal_hist/models_all/sig_kl_{kl_tag}", exist_ok=True)
        #remove the colors from the series_all_models to avoid confusion in the legend, since all models will have the same color for signal and background
        for key in series_all_models:
            series_all_models[key]["style"].pop("color", None)
            
        for log in [False, True]:
            (
                HEPPlotter("CMS")
                .set_output(
                    f"{plot_dir}/background_signal_hist/models_all/sig_kl_{kl_tag}/background_signal_hist_models_all_sig_kl_{kl_tag}{'_log' if log else ''}"
                )
                .set_data(series_all_models)
                .set_labels(
                    xlabel="SPANet Classification Score",
                    ylabel="Normalized Counts",
                )
                .set_options(
                    normalize_1d_histo=True,
                    set_ylim=True,
                    legend_font_size=20,
                    y_log=True if log else False,
                    legend=True,
                    legend_loc="upper left",
                    grid=True,
                    ylim_bottom_value=1e-4 if log else 0.0,
                    ylim_top_value=5 if log else 0.3,
                    # ylim_top_factor=2,
                )
                .set_plot_config(
                    figsize=[13, 13],
                    cmstext="Private"
                )
                .add_annotation(0.6, 0.95, f"Region: {args.region}", ha="left", va="center", fontsize=20)
                .add_annotation(0.6, 0.90, rf"sig $\kappa_\lambda$ = {kl_string}", ha="left", va="center", fontsize=20)
                .add_annotation(0.6, 0.85, rf"bkg $\kappa_\lambda$ = {kl_bkg_string}", ha="left", va="center", fontsize=20)
                .run()
            )


def read_class_labels(*h5files):
    """Class labels saved by coffea_to_h5_direct.py in the first of the h5
    files that has them, as a list of str; None if no file has them."""
    for h5file in h5files:
        labels = h5file.attrs.get(CLASS_LABELS_ATTR)
        if labels is not None:
            return [
                lbl.decode() if isinstance(lbl, bytes) else str(lbl)
                for lbl in np.atleast_1d(labels)
            ]
    return None


def class_label(sub_dict, index):
    """Label of class ``index``: from the ``class_labels`` list of the model
    (see ``main``), else ``class <index>``."""
    labels = sub_dict.get("class_labels") or []
    return str(labels[index]) if index < len(labels) else f"class {index}"


def label_tag(label):
    """``label`` usable in a file or directory name."""
    return re.sub(r"[^A-Za-z0-9.+-]+", "_", str(label)).strip("_")


def multiclass_pair_entry(sub_dict, sig, bkg):
    """Binary entry of a multiclass model for class ``sig`` against class
    ``bkg``: only the events of the two classes are kept, the true class is 1
    for ``sig`` and 0 for ``bkg``, and the score is p_sig / (p_sig + p_bkg),
    which is the score of a binary classifier of the two classes."""
    probs = sub_dict["probs"]
    true_class = sub_dict["true_class"]
    sel = (true_class == sig) | (true_class == bkg)
    p_sig, p_bkg = probs[sel, sig], probs[sel, bkg]
    denom = p_sig + p_bkg
    score = np.divide(p_sig, denom, out=np.full_like(p_sig, 0.5), where=denom > 0)

    pre = sub_dict["pre_region"]
    sel_pre = (pre["true_class"] == sig) | (pre["true_class"] == bkg)

    entry = {
        k: v for k, v in sub_dict.items()
        if not isinstance(v, np.ndarray) and k != "pre_region"
    }
    entry |= {
        "spanet_class": score,
        "true_class": (true_class[sel] == sig).astype(int),
        "weights": sub_dict["weights"][sel],
        "kls": sub_dict["kls"][sel],
        "pre_region": {
            "true_class": (pre["true_class"][sel_pre] == sig).astype(int),
            "weights": pre["weights"][sel_pre],
            "kls": pre["kls"][sel_pre],
        },
        "label": f"{sub_dict['label']} - {class_label(sub_dict, sig)} vs {class_label(sub_dict, bkg)}",
        "sig_label": class_label(sub_dict, sig),
        "bkg_label": class_label(sub_dict, bkg),
    }
    return entry


def classification_heads_hist(class_dict, plot_dir, no_weights, kl, kl_bkg="all"):
    """Histogram of the score of every output of the classification head of
    the multiclass models, one distribution per true class."""
    kl_string = kl if type(kl) == str else f"{kl:.2f}"
    kl_tag = kl_string.replace("-", "m").replace(".", "p")
    kl_bkg_string = kl_bkg if type(kl_bkg) == str else f"{kl_bkg:.2f}"
    logger.info(f"Plotting classification head histograms for signal kl = {kl_string}, background kl = {kl_bkg_string}...")

    for model_name, sub_dict in class_dict.items():
        probs = sub_dict["probs"]
        true_class = sub_dict["true_class"]
        weights = sub_dict["weights"]

        for head in range(probs.shape[1]):
            head_label = class_label(sub_dict, head)
            series = {}
            for c in sub_dict["classes"]:
                mask = true_class == c
                if not mask.any():
                    continue
                w = None if no_weights else weights[mask]
                hist = Hist.new.Regular(
                    50, 0, 1, name=f"{head_label} score", flow=False
                ).Weight()
                hist.fill(probs[mask, head], weight=w)
                series[class_label(sub_dict, c)] = {
                    "data": hist,
                    "style": {
                        "histtype": "step",
                        "alpha": 0.5,
                        "weights": w,
                        "color": CMS_COLORS[c % len(CMS_COLORS)],
                    },
                }
            if not series:
                continue

            out_dir = f"{plot_dir}/classification_heads_hist/{model_name}/sig_kl_{kl_tag}"
            os.makedirs(out_dir, exist_ok=True)
            for log in [False, True]:
                (
                    HEPPlotter("CMS")
                    .set_output(
                        f"{out_dir}/classification_head_{label_tag(head_label)}_{model_name}_sig_kl_{kl_tag}{'_log' if log else ''}"
                    )
                    .set_data(series)
                    .set_labels(
                        xlabel=f"{sub_dict['label']} - {head_label} score",
                        ylabel="Normalized Counts",
                        xlabel_fontsize=16,
                        ylabel_fontsize=16,
                    )
                    .set_options(
                        normalize_1d_histo=True,
                        legend_font_size=20,
                        y_log=True if log else False,
                        legend=True,
                        legend_loc="upper left",
                        grid=True,
                        ylim_bottom_value=1e-4 if log else 0.0,
                        ylim_top_value=10 if log else 0.3,
                    )
                    .set_plot_config(
                        figsize=[13, 13],
                        cmstext="Private"
                    )
                    .add_annotation(0.6, 0.95, f"Region: {args.region}", ha="left", va="center", fontsize=20)
                    .add_annotation(0.6, 0.90, rf"sig $\kappa_\lambda$ = {kl_string}", ha="left", va="center", fontsize=20)
                    .add_annotation(0.6, 0.85, rf"bkg $\kappa_\lambda$ = {kl_bkg_string}", ha="left", va="center", fontsize=20)
                    .run()
                )


def get_kl_mask(kls_arr, true_class, kl, kl_bkg):
    """Mask selecting the signal with the given kl and the background with the
    given kl_bkg; None if no event has the signal kl."""
    is_bkg = true_class == 0
    if kl_bkg == "all":
        bkg_mask = is_bkg
    else:
        bkg_mask = is_bkg & (kls_arr == float(kl_bkg))
    if kl == "all":
        return ~is_bkg | bkg_mask
    if np.any(kls_arr == float(kl)):
        return (kls_arr == float(kl)) | (kls_arr == 9999.) | bkg_mask
    return None


def main():
    class_dict = {}
    roc_values_dict = {}

    for model_name, model_dict in spanet_dict.items():
        logger.info(f"Loading new file {model_name}")
        for key, val in model_dict.items():
            logger.info(f"{key}: {val}")

        spanetfile = h5py.File(model_dict["file"], "r")
        truefile = h5py.File(true_dict[model_dict["true"]]["name"], "r")

        true_dict_entry = true_dict[model_dict["true"]]
        jet_coll_higgs = true_dict_entry.get("jet_coll_higgs", "Jet")
        jet_coll_vbf = true_dict_entry.get("jet_coll_vbf", None)
        n_higgs_jets = true_dict_entry.get("n_higgs_jets", 4)

        model_dict.pop("file")
        model_dict.pop("true")

        missing = helpers.missing_region_inputs(args.region, spanetfile)
        if missing:
            logger.warning(
                f"Model {model_name} is left out: the region {args.region} needs "
                f"{', '.join(missing)}, which {spanetfile.filename} does not hold"
            )
            continue

        mask_region_spanet = helpers.get_region_mask(args.region, spanetfile, True, jet_coll_higgs=jet_coll_higgs, jet_coll_vbf=jet_coll_vbf, n_higgs_jets=n_higgs_jets)

        probs = spanetfile["CLASSIFICATIONS"]["EVENT"]["class"][()][mask_region_spanet]
        spanet_class = probs[:, 1]
        true_class = truefile["CLASSIFICATIONS"]["EVENT"]["class"][()][mask_region_spanet]
        weights = truefile["WEIGHTS"]["weight"][()][mask_region_spanet]
        logger.info(f"Weights array shape: {weights.shape}, sum: {weights.sum():.2f}, mean: {weights.mean():.2e}")

        try:
            kls = spanetfile["INPUTS"]["Event"]["kl"][()][mask_region_spanet]
        except KeyError:
            kls = np.ones_like(weights) * 9999.

        # events before the region mask, to compute the efficiencies of the
        # score cut wrt them (see EFFICIENCY_WRT_PRE_REGION)
        true_class_pre = truefile["CLASSIFICATIONS"]["EVENT"]["class"][()]
        weights_pre = truefile["WEIGHTS"]["weight"][()]
        try:
            kls_pre = spanetfile["INPUTS"]["Event"]["kl"][()]
        except KeyError:
            kls_pre = np.ones_like(weights_pre) * 9999.

        # more than two true classes: a multiclass classifier, whose classes
        # are compared pairwise (see multiclass_pair_entry)
        classes = np.unique(true_class_pre).astype(int).tolist()
        multiclass = len(classes) > 2
        if multiclass:
            logger.info(f"Model {model_name} is a multiclass classifier with classes {classes}")

        class_dict[model_name] = {
            "spanet_class": spanet_class,
            "probs": probs,
            "classes": classes,
            "multiclass": multiclass,
            "true_class": true_class,
            "weights": weights,
            "kls": kls,
            # a dict, so the kl masking below leaves it untouched
            "pre_region": {
                "true_class": true_class_pre,
                "weights": weights_pre,
                "kls": kls_pre,
            },
        } | model_dict

        # class labels: from the command line, else from the model entry of
        # the configuration, else from the h5 files, else class 0, 1, ...
        if args.class_labels:
            class_labels, source = list(args.class_labels), "the command line"
        elif model_dict.get("class_labels"):
            class_labels, source = list(model_dict["class_labels"]), "the configuration"
        else:
            class_labels = read_class_labels(truefile, spanetfile)
            source = "the h5 files"
        if class_labels:
            logger.info(f"Model {model_name}: class labels {class_labels} from {source}")
            n_classes = max(probs.shape[1], max(classes) + 1)
            if len(class_labels) < n_classes:
                logger.warning(
                    f"Model {model_name}: {len(class_labels)} class labels for "
                    f"{n_classes} classes, the classes without a label are called "
                    "'class <index>'"
                )
        else:
            logger.info(
                f"Model {model_name}: no class labels found, the classes are called "
                "'class 0', 'class 1', ..."
            )
        class_dict[model_name]["class_labels"] = class_labels or []

    if not class_dict:
        logger.error(
            f"{MISSING_SAMPLES_MESSAGE}: no model has the inputs the region "
            f"'{args.region}' needs"
        )
        sys.exit(MISSING_SAMPLES_EXIT)

    for model_name, model_dict in roc_dict.items():
        logger.info(f"Loading new file {model_name}")
        for key, val in model_dict.items():
            logger.info(f"{key}: {val}")

        np_arrays = np.load(model_dict["file"])
        roc_values_dict[model_name] = {}
        model_dict.pop("file")

        for var_name in np_arrays.keys():
            kl = var_name.split("kl_")[-1]
            if kl not in roc_values_dict[model_name]:
                roc_values_dict[model_name][kl] = {}

            roc_values_dict[model_name][kl] |= {
                var_name: np_arrays[var_name],
            } | model_dict

    kls_signal = list(np.unique(kls[true_class == 1]))
    kls_background = list(np.unique(kls[true_class == 0]))
    print("Separating kl for signal", kls_signal)
    print("Separating kl for background", kls_background)

    if "full" in args.kl_signal:
        kls_to_plot = ["all"] + kls_signal
    else:
        kl_signal_requested = set()
        for v in args.kl_signal:
            kl_signal_requested.add(v if v == "all" else float(v))
        kls_to_plot = [kl for kl in ["all"] + kls_signal if (kl if kl == "all" else float(kl)) in kl_signal_requested]
    print(f"Plotting signal kl values: {kls_to_plot}")

    if "full" in args.kl_background:
        kls_background_to_plot = ["all"] + kls_background
    else:
        kl_background_requested = set()
        for v in args.kl_background:
            kl_background_requested.add(v if v == "all" else float(v))
        kls_background_to_plot = [kl for kl in ["all"] + kls_background if (kl if kl == "all" else float(kl)) in kl_background_requested]
    print(f"Plotting background kl values: {kls_background_to_plot}")

    for kl_bkg in kls_background_to_plot:
        kl_bkg_string = kl_bkg if type(kl_bkg) == str else f"{kl_bkg:.2f}"
        kl_bkg_tag = kl_bkg_string.replace("-", "m").replace(".", "p")
        plot_dir_bkg = f"{args.plot_dir}/bkg_kl_{kl_bkg_tag}"
        logger.info(f"Plotting for background kl = {kl_bkg_string} in {plot_dir_bkg}")

        roc_info_dict = {}
        for kl in kls_to_plot:
            class_dict_kl = {}
            for model_name, sub_dict in class_dict.items():
                mask_kl = get_kl_mask(sub_dict["kls"], sub_dict["true_class"], kl, kl_bkg)
                if mask_kl is None:
                    continue
                class_dict_kl[model_name] = {
                    k: (v[mask_kl] if isinstance(v, np.ndarray) else v)
                    for k, v in sub_dict.items()
                }
                pre = sub_dict["pre_region"]
                mask_kl_pre = get_kl_mask(pre["kls"], pre["true_class"], kl, kl_bkg)
                class_dict_kl[model_name]["pre_region"] = {
                    k: v[mask_kl_pre] for k, v in pre.items()
                }

            binary_dict_kl = {k: v for k, v in class_dict_kl.items() if not v["multiclass"]}
            multi_dict_kl = {k: v for k, v in class_dict_kl.items() if v["multiclass"]}

            roc_curve_compare_weights(
                binary_dict_kl, roc_values_dict, plot_dir_bkg, args.fpr_cutoff, args.no_weights, kl, roc_info_dict, kl_bkg=kl_bkg
            )
            precision_recall_curve_function(binary_dict_kl, plot_dir_bkg, args.no_weights, kl, kl_bkg=kl_bkg)
            signal_background_hist(binary_dict_kl, plot_dir_bkg, args.no_weights, kl, kl_bkg=kl_bkg)

            if not multi_dict_kl:
                continue

            # multiclass models: the score of every output of the head, and the
            # binary plots for every ordered pair of classes (signal, background)
            classification_heads_hist(multi_dict_kl, plot_dir_bkg, args.no_weights, kl, kl_bkg=kl_bkg)
            pair_dicts = {}
            for model_name, sub_dict in multi_dict_kl.items():
                for sig in sub_dict["classes"]:
                    for bkg in sub_dict["classes"]:
                        if sig == bkg:
                            continue
                        entry = multiclass_pair_entry(sub_dict, sig, bkg)
                        if len(np.unique(entry["true_class"])) < 2:
                            continue
                        pair_tag = (
                            f"sig_{label_tag(class_label(sub_dict, sig))}"
                            f"_vs_bkg_{label_tag(class_label(sub_dict, bkg))}"
                        )
                        pair_dicts.setdefault(pair_tag, {})[f"{model_name}_{pair_tag}"] = entry
            for pair_tag, pair_dict in pair_dicts.items():
                plot_dir_pair = f"{plot_dir_bkg}/{pair_tag}"
                roc_curve_compare_weights(
                    pair_dict, {}, plot_dir_pair, args.fpr_cutoff, args.no_weights, kl, roc_info_dict, kl_bkg=kl_bkg
                )
                precision_recall_curve_function(pair_dict, plot_dir_pair, args.no_weights, kl, kl_bkg=kl_bkg)
                signal_background_hist(pair_dict, plot_dir_pair, args.no_weights, kl, kl_bkg=kl_bkg)

        # save the fpr and tpr in a npz file
        os.makedirs(f"{plot_dir_bkg}/roc_curves", exist_ok=True)
        np.savez(
            f"{plot_dir_bkg}/roc_curves/tpr_fpr_all_kl_all_models.npz",
            **roc_info_dict
        )


if __name__ == "__main__":
    logger.debug(spanet_dict)
    logger.debug(true_dict)
    main()
    
    logger.info("ROC curves, precision-recall curves and score histograms saved in {}".format(args.plot_dir))
