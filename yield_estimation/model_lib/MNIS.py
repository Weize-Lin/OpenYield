# Current public defaults; JSON may override only these parameters.
DEFAULT_PARAMETERS = {'pilot_fraction': 0.4, 'center_blend': 0.4, 'target_fraction': 0.2, 'gaussian_std_scale': 1.0, 'batch_size': 1000}

from ._initialization_bounds import resolve_initialization_bounds
import json
import numpy as np
import time
import os
from pathlib import Path
from yield_estimation.tool.util import write_data2csv, seed_set
from yield_estimation.tool.Distribution.normal_v1 import norm_dist
from yield_estimation.tool.Distribution.defensive_mixture import DefensiveMixture
class MNISBudgetReached(RuntimeError):
    """The next full batch does not fit; no simulator call was made."""


class MNIS():
    threshold = 3.745662e-09
    _BOUND_FILE_MAP = {
        18: 'model_18_bound.txt',
        108: 'model_108_bound.txt',
        576: 'model_bound_576.txt',
        2304: 'model_bound_2304.txt'
    }
    def __init__(self, mc_testbench, f_norm, feature_num, means, g_sam_val, initial_fail_num, initial_sample_each, IS_num, FOM_num, g_cal_val, IS_bound_num, seed=0, IS_bound_on=False, *, target=(1, 1), operation="read", initialization_bounds=None, proposal_variance=None, target_fraction=0.):
        self.mc_testbench = mc_testbench
        self.target = tuple(target)
        self.operation = operation
        if not 0 <= target_fraction < 1:
            raise ValueError("MNIS target_fraction must be in [0, 1)")
        self.target_fraction = target_fraction
        self.configured_proposal_variance = (
            None if proposal_variance is None else np.asarray(proposal_variance, dtype=float)
        )
        if self.configured_proposal_variance is not None and (
                self.configured_proposal_variance.shape != (feature_num,)
                or not np.isfinite(self.configured_proposal_variance).all()
                or (self.configured_proposal_variance <= 0).any()):
            raise ValueError("Configured proposal variance needs one positive finite value per parameter")
        self.feature_num =feature_num
        self.means = means
        self.f_norm, self.g_sam_val, self.initial_fail_num, self.initial_sample_each, self.IS_num, self.FOM_num = f_norm, g_sam_val, initial_fail_num, initial_sample_each, IS_num, FOM_num
        self.seed = seed
        self.IS_bound_num, self.IS_bound_on, self.g_cal_val = IS_bound_num, IS_bound_on, g_cal_val
        seed_set(seed)
        bounds = resolve_initialization_bounds(feature_num, initialization_bounds, self._BOUND_FILE_MAP)
        self.up_bounds = bounds[0, :]
        self.low_bounds = bounds[1, :]
        self.bound = np.vstack([self.low_bounds, self.up_bounds])
    def _charge(self, count):
        research = getattr(self, "research", None)
        if research:
            research.check_draw_limit(self, count)
        if self.strict_budget and self.submitted_samples + count > self.sample_budget:
            raise MNISBudgetReached(
                f"Used {self.submitted_samples}/{self.sample_budget}; "
                f"next {self.phase} batch needs {count}"
            )
        self.submitted_samples += count
        self.phase_samples[self.phase] += count

    def _simulate(self, x, *, charge=True):
        count = x.shape[0]
        if charge:
            self._charge(count)
        research = getattr(self, "research", None)
        invoke = self.mc_testbench.run_mc_simulation if research is None else research.simulate
        phase = {} if research is None else {"phase": self.phase}
        result = invoke(**phase,
            operation=self.operation, target_row=self.target[0], target_col=self.target[1], mc_runs=count, vars=x,
        )
        if np.asarray(result[0]).size != count:
            raise RuntimeError("MNIS simulator returned an unexpected number of delays")
        if research and research.profile["mode"] == "variant" and self.phase == "recheck" and not self.indicator(result[0]).all():
            raise RuntimeError("Selected failed point did not fail on recheck")
        self.returned_samples += count
        return result

    def _supported_estimation(self, x, proposal):
        """Keep all proposal draws in the denominator; simulate only target-supported rows."""
        support = np.asarray(self.f_norm.in_support(x), dtype=bool).reshape(-1)
        if support.size != len(x):
            raise ValueError("Target support mask has the wrong length")
        log_f = np.asarray(self.f_norm.log_pdf(x)).reshape(-1)
        log_g = np.asarray(proposal.log_pdf(x)).reshape(-1)
        if (log_f.size != len(x) or log_g.size != len(x)
                or not np.isfinite(log_g).all()
                or not np.isfinite(log_f[support]).all()
                or not np.isneginf(log_f[~support]).all()):
            raise ValueError("Target/proposal log density is inconsistent with explicit support")
        self._charge(len(x))
        self.zero_target_samples += int((~support).sum())
        self.estimation_draws += len(x)
        indicator = np.zeros(len(x), dtype=bool)
        # These NaNs are unobserved placeholders, never passed to indicator or a read report.
        delays = np.full(len(x), np.nan)
        record = dict(samples=x.copy(), support=support.copy(), log_f=log_f.copy(),
                      log_g=log_g.copy(), delays=delays, status="pending")
        research = getattr(self, "research", None)
        if research:
            research.capture_proposal(record, proposal)
        self.estimation_records.append(record)
        if support.any():
            try:
                y, _, _, _ = self._simulate(x[support], charge=False)
                delays[support] = np.asarray(y).ravel()
                indicator[support] = self.indicator(delays[support])
            except BaseException:
                record["status"] = "unresolved"
                raise
        record["indicator"] = indicator.copy()
        record["status"] = "evaluated"
        return log_f, log_g, indicator

    def save_y_to_txt(self, y, file_path):
        if len(y.shape) != 2 or y.shape[1] != 1:
            raise ValueError("输入的数组不是 n*1 的形状。")
        with open(file_path, 'a') as f:
            np.savetxt(f, y, fmt='%e')
    def indicator(self, y):
        return ~np.isfinite(y) | (y > self.threshold) | (y < 0)
     # Save Monte Carlo simulation results to a CSV file

    def _calculate_val(self, x, y, f_x, g_x):
        log_f_val = f_x.log_pdf(x).reshape([-1])
        log_g_val = g_x.log_pdf(x).reshape([-1])
        I_val = self.indicator(y).reshape([-1])
        return log_f_val, log_g_val, I_val

    def _calculate_fail_rate_this_round(self, log_f_val, log_g_val, I_val):
        IS_num = log_f_val.shape[0]
        w_val = np.exp(log_f_val - log_g_val)
        #print(IS_num,log_f_val)
        #print(log_g_val)
        w_val[(w_val == np.inf)] = 1e290

        fail_rate_this_round = (w_val * I_val).sum() / IS_num
        return fail_rate_this_round

    def _calculate_fail_rate(self, fail_rate_this_round, fail_rate_list):
        fail_rate = (sum(fail_rate_list) + fail_rate_this_round) / (len(fail_rate_list) + 1)
        return fail_rate

    def _calculate_FOM(self, fail_rate_list, FOM_num):
        length = len(fail_rate_list)
        assert length >= 1
        if length == 1 or np.mean(fail_rate_list[-FOM_num:]) == 0:
            return 1
        else:
            # print("std", np.std(fail_rate_list[-FOM_num:]))
            return np.std(fail_rate_list[-FOM_num:]) / np.mean(fail_rate_list[-FOM_num:])

    def _save_result(self, P_fail, FOM, num, used_time, seed):
        data_info_list = [[P_fail], [FOM], [num], [used_time]]

        write_data2csv(tgt_dir=os.path.join("./results/MNIS"),
                       tgt_name=f"MNIS_{self.operation}_{self.feature_num}.csv",
                       head_info=('Pfail', 'FOM', 'num', 'used_time'),
                       data_info=data_info_list)

    def _initial_sampling(self, initial_fail_num, sample_num_each_sphere):
        captured_fail_data_num = 0
        iter_count = 0
        capture_any_fail_data_flag = False
        feat_num = self.feature_num  # feature number of x

        while captured_fail_data_num < initial_fail_num:
            new_x = np.random.uniform(low=self.low_bounds, high=self.up_bounds,
                                      size=[sample_num_each_sphere, feat_num])
            num_mc = new_x.shape[0]
            #print(num_mc)
            y, w_pavg, _, _ = self._simulate(new_x)
            new_y = y.reshape(num_mc,1)
            # print(new_y)
            y_labels = self.indicator(new_y).reshape([-1])

            if y_labels.any() == True:
                failed_x = new_x[y_labels]

                if capture_any_fail_data_flag == False:
                    x_samples = failed_x
                else:
                    x_samples = np.vstack([x_samples, failed_x])

                capture_any_fail_data_flag = True
                captured_fail_data_num += failed_x.shape[0]

            iter_count += 1
            print(iter_count, y_labels.any())

        x_samples = x_samples[0:initial_fail_num, :]  # discard excess samples
        sample_total_num = iter_count * sample_num_each_sphere
        return x_samples, sample_total_num

    def _IS_bound(self, x, IS_bound_num):
        low_bound_full = np.ones(x.shape) * self.low_bounds * IS_bound_num
        high_bound_full = np.ones(x.shape) * self.up_bounds * IS_bound_num
        x[x<low_bound_full] = low_bound_full[x<low_bound_full]
        x[x>high_bound_full] = high_bound_full[x>high_bound_full]
        return x


    def _start_paper(self, max_num):
        """Dolecek et al., ICCAD 2008: explicit III calibration or IV-A candidate route.

        The default executes III's pilot calibration; the explicit historical
        candidate route remains available. Neither route is a gradient optimizer.
        """
        from .paper_common import PaperRuntime, GaussianProposal
        from ._recorded_algorithm import AlgorithmBudgetReached
        from yield_estimation.evaluation.research import InitializationInsufficient
        s = self.paper_settings
        basis = ('Dolecek2008_III_calibrated_minimum_norm' if s['search_rule']=='calibrated_shifts'
                 else 'Dolecek2008_IV-A_finite_candidate_search')
        r = PaperRuntime(self, max_num, 'mnis', s, basis)
        if s['search_rule']=='calibrated_shifts':
            return self._start_calibrated_paper(r, s)
        count = s['candidate_count']
        r.check(count, 'initialization')
        z = r.initial_rng.uniform(-s['box_sigma'], s['box_sigma'], (count, self.feature_num))
        x = r.physical(z)
        if not self.f_norm.in_support(x).all():
            raise ValueError('MNIS initialization box leaves physical target support')
        values, failed = r.measure(x, 'initialization')
        indices = np.flatnonzero(failed)
        selected = indices[np.argmin(np.sum(z[indices]**2, axis=1))] if len(indices) else None
        r.initialize(x, values, failed, [] if selected is None else [selected],
                     dict(box_sigma=s['box_sigma'], all_candidates_evaluated=True,
                          selection='minimum_process_standardized_L2_among_failed_candidates',
                          calibrated_half_failure_probability=False))
        if selected is None:
            r.finish('no_failed_candidate')
            raise InitializationInsufficient('Full MNIS candidate set has no failed candidate')
        self.x_fail = x[[selected]]
        self.y_fail = values[[selected], None]
        r.recheck(self.x_fail)
        proposal = GaussianProposal(self.f_norm, z[[selected]])
        r.emit('center', candidate=int(selected), center_z=z[selected].tolist(),
               standardized_norm=float(np.linalg.norm(z[selected])))
        try:
            while True:
                r.formal(proposal, s['formal_batch'])
        except AlgorithmBudgetReached:
            r.finish('next_whole_formal_batch_exceeds_budget')
            raise

    def _start_calibrated_paper(self, r, s):
        """ICCAD 2008 III: calibrate candidate shifts before minimizing Eq. (6).

        The paper gives 100 pilot draws as an example, but does not prescribe
        the finite search size or numerical meaning of approximately one half.
        Both are explicit settings; this is not a gradient search or a claim
        that the finite candidates contain the global minimum-norm shift.
        """
        import json
        from pathlib import Path
        from .paper_common import GaussianProposal
        from ._recorded_algorithm import AlgorithmBudgetReached
        from yield_estimation.evaluation.research import InitializationInsufficient
        count, trials = s['candidate_count'], s['calibration_trials']
        r.check(count*trials, 'initialization')
        shifts = r.initial_rng.uniform(-s['box_sigma'], s['box_sigma'], (count,self.feature_num))
        rows, eligible = [], []
        data = dict(schema_version=1, method=r.basis, status='in_progress',
                    identity=getattr(getattr(self,'research',None),'identity',None),
                    simulated_rows=0, candidates=rows, found_failed_candidates=None,
                    candidate_semantics='mean shifts; center labels are not measured by pilots',
                    calibration_interval=[s['calibration_lower'],s['calibration_upper']],
                    selection=dict(rule='minimum_standardized_shift_norm_after_calibration',selected_ids=[]))
        try:
            for i, shift in enumerate(shifts):
                proposal=GaussianProposal(self.f_norm,shift[None,:])
                x=proposal.sample(trials,r.initial_rng)
                supported=self.f_norm.in_support(x)
                # Pilots sample the same shifted Gaussian as the formal stage.
                # A target-zero draw has no physical label, but remains in this
                # proposal event-frequency denominator and in the draw budget.
                self.submitted_samples += trials
                self.phase_samples['initialization']=self.phase_samples.get('initialization',0)+trials
                self.zero_target_samples += int((~supported).sum())
                failed=np.zeros(trials,dtype=bool)
                if supported.any():
                    _,failed[supported]=r.measure(x[supported],'initialization',charge=False)
                fraction=float(failed.mean())
                acceptable=s['calibration_lower']<=fraction<=s['calibration_upper']
                row=dict(id=f'shift-{i+1}',parameters=r.physical(shift).tolist(),
                         center_measurement=None,center_label='not_measured',
                         pilot_count=trials,pilot_supported=int(supported.sum()),
                         pilot_failed=int(failed.sum()),pilot_failure_fraction=fraction,
                         reasonable=bool(acceptable),standardized_norm=float(np.linalg.norm(shift)))
                rows.append(row)
                data['simulated_rows']=self.phase_samples['initialization']
                if acceptable:eligible.append(i)
                r.emit('shift_calibration',candidate=i,shift_z=shift.tolist(),**row)
            if not eligible:
                data['status']='insufficient'
                r.finish('no_shift_passed_probability_half_calibration')
                raise InitializationInsufficient('No shift passed the frozen MNIS pilot interval')
            chosen=min(eligible,key=lambda i:np.dot(shifts[i],shifts[i]))
            data['status']='selected'
            data['selection']['selected_ids']=[rows[chosen]['id']]
            data['eligible_shift_count']=len(eligible)
        except BaseException:
            if data['status']=='in_progress':data['status']='error'
            raise
        finally:
            research=getattr(self,'research',None)
            if research:research.initialization=data
            Path('initialization.json').write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        self.x_fail=r.physical(shifts[[chosen]])
        # The mean of a half-failure shift need not itself be a failing point.
        # Preserve this recheck's real label, never require/relabel it as failed.
        r.recheck(self.x_fail,require_failure=False)
        r.emit('center',candidate=chosen,center_z=shifts[chosen].tolist(),
               standardized_norm=float(np.linalg.norm(shifts[chosen])),
               search_rule='calibrated_shifts',pilot_failure_fraction=rows[chosen]['pilot_failure_fraction'])
        proposal=GaussianProposal(self.f_norm,shifts[[chosen]])
        try:
            while True:r.formal(proposal,s['formal_batch'])
        except AlgorithmBudgetReached:
            r.finish('next_whole_formal_batch_exceeds_budget')
            raise

    def _start_current(self, budget):
        """Target pilot, nearest failure, shifted center, fixed Gaussian/target quotas.

        Preserve the tested senior configuration's input and RNG order. All pilot
        indicators enter once; formal weights use the complete formal mixture.
        The formal quota is evaluated fully before publishing an estimate.
        """
        from .paper_common import PaperRuntime, GaussianProposal
        from yield_estimation.evaluation.research import InitializationInsufficient

        s = self.paper_settings
        r = PaperRuntime(self, budget, 'mnis', s,
                         'target pilot; minimum-norm failure; scaled center; exact target mixture')
        self.estimate_ready = False
        rng = np.random.default_rng(self.seed)
        previous_rng = self.f_norm.rng
        self.f_norm.rng = rng
        try:
            pilot_count = min(budget - 1, max(1, int(round(budget * s['pilot_fraction']))))
            pilot = self.f_norm.sample(pilot_count)
            pilot_values, pilot_failed = [], []
            for first in range(0, pilot_count, s['batch_size']):
                x = pilot[first:first+s['batch_size']]
                values, failed = r.measure(x, 'initialization')
                log_f = np.asarray(self.f_norm.log_pdf(x)).reshape(-1)
                self.estimation_records.append(dict(samples=x.copy(), support=np.ones(len(x), dtype=bool),
                    log_f=log_f, log_g=log_f.copy(), indicator=failed.copy(), delays=values.copy(),
                    stage='pilot', status='evaluated', from_target=np.ones(len(x), dtype=bool),
                    proposal_json='{"type":"exact_configured_target","stage":"pilot"}'))
                pilot_values.extend(values)
                pilot_failed.extend(failed)
            pilot_values, pilot_failed = np.asarray(pilot_values), np.asarray(pilot_failed, dtype=bool)
            indices = np.flatnonzero(pilot_failed)
            if len(indices):
                nearest = np.linalg.norm(r.standardized(pilot[indices]), axis=1).argmin()
                chosen = int(indices[nearest])
                selection = 'nearest_standardized_failure'
            else:
                # Keep the tested source's fallback and disclose that no failure was found.
                chosen = int(np.argmin(pilot_values) if self.operation.endswith('snm')
                             else np.argmax(pilot_values))
                selection = 'worst_observed_pilot_no_failure'
            anchor = pilot[chosen]
            center = s['center_blend'] * anchor + (1 - s['center_blend']) * r.means
            self.x_fail = anchor[None, :].copy()
            r.initialize(pilot, pilot_values, pilot_failed, [chosen],
                         dict(selection_rule=selection, pilot_fraction=s['pilot_fraction'],
                              pilot_contributes=True, center_blend=s['center_blend']))
            r.emit('center', anchor_parameters=anchor.tolist(), center_parameters=center.tolist(),
                   center_z=r.standardized(center).tolist(), center_blend=s['center_blend'],
                   selection_rule=selection)

            remaining = budget - pilot_count
            target_count = int(round(remaining * s['target_fraction']))
            if s['target_fraction'] > 0 and remaining > 1:
                target_count = max(1, min(remaining-1, target_count))
            gaussian_count = remaining - target_count
            actual_fraction = target_count / remaining
            # A one-component choice still consumes RNG in the tested source.
            rng.choice(1, size=gaussian_count, p=[1.])
            variance = self.f_norm.sigma ** 2 * s['gaussian_std_scale'] ** 2
            gaussian = center + rng.normal(size=(gaussian_count, len(r.means))) * np.sqrt(variance)
            draws = np.vstack([gaussian, self.f_norm.sample(target_count)])
            proposal = GaussianProposal(self.f_norm, r.standardized(center)[None, :],
                                        target_fraction=actual_fraction, std_scale=s['gaussian_std_scale'])
            log_f = np.asarray(self.f_norm.log_pdf(draws)).reshape(-1)
            log_g = np.asarray(proposal.log_pdf(draws)).reshape(-1)
            support = np.asarray(self.f_norm.in_support(draws), dtype=bool)
            r.emit('formal_plan', gaussian_samples=gaussian_count, target_samples=target_count,
                   actual_target_fraction=actual_fraction, proposal=proposal.snapshot(),
                   estimate_policy='publish only after complete fixed formal quota')
            for first in range(0, remaining, s['batch_size']):
                stop = min(first+s['batch_size'], remaining)
                x = draws[first:stop]
                supported = support[first:stop]
                record = dict(samples=x.copy(), support=supported.copy(), log_f=log_f[first:stop].copy(),
                    log_g=log_g[first:stop].copy(), indicator=np.zeros(len(x), dtype=bool),
                    delays=np.full(len(x), np.nan), status='pending', stage='formal',
                    from_target=np.arange(first, stop) >= gaussian_count,
                    proposal_json=json.dumps(proposal.snapshot()))
                self.estimation_records.append(record)
                r.check(len(x), 'estimation')
                self.submitted_samples += len(x)
                self.phase_samples['estimation'] = self.phase_samples.get('estimation', 0) + len(x)
                self.zero_target_samples += int((~supported).sum())
                try:
                    if supported.any():
                        values, failed = r.measure(x[supported], 'estimation', charge=False)
                        record['delays'][supported] = values
                        record['indicator'][supported] = failed
                    record['status'] = 'evaluated'
                except BaseException:
                    record['status'] = 'unresolved'
                    raise
            r.update_estimate()
            self.last_estimate.update(formal_samples=remaining, pilot_samples=pilot_count,
                                      contributing_samples=budget)
            self.estimate_ready = True
            r.finish('complete_fixed_budget')
        finally:
            self.f_norm.rng = previous_rng

    def start_estimate(self, max_num=None, *, strict_budget=False, skip_zero_target=False):
        """
            call this function to start the yield estimation process,
            and the numerical results will be saved in "./results/MNIS_case3.csv" automatically.

            :param f_norm: the origin MC distribution, usually a Gaussian distribution
            :param initial_fail_num: the number of initial failed sample
            :param initial_sample_each: the number of samples each time during initial sampling
            :param IS_num: the number of importance sampling (IS) during each importance sampling iteration
            :param g_sam_val: the used variance of importance distribution during sampling
            :param FOM_num: the used number of latest fail rates to calculate FOM
        """
        if getattr(self, "paper_settings", {}).get("search_rule") == "target_pilot":
            return self._start_current(max_num)
        if getattr(self, "paper_settings", None) is not None:
            return self._start_paper(max_num)

        if strict_budget and (type(max_num) is not int or max_num < 1):
            raise ValueError("Strict MNIS budget must be a positive integer")
        if any(type(n) is not int or n < 1 for n in
               (self.initial_fail_num, self.initial_sample_each, self.IS_num)):
            raise ValueError("MNIS sample counts must be positive integers")
        if skip_zero_target and (self.IS_bound_on or not callable(getattr(self.f_norm, "in_support", None))):
            raise ValueError("Zero-target handling requires explicit support and no sample clipping")
        if self.target_fraction and not (strict_budget and skip_zero_target):
            raise ValueError("Defensive mixture requires a strict budget and explicit target support")
        self.zero_target_samples = 0
        self.estimation_draws = 0
        self.estimation_records = []
        self.strict_budget = strict_budget
        self.sample_budget = max_num
        self.submitted_samples = 0
        self.returned_samples = 0
        self.phase_samples = dict(initialization=0, recheck=0, estimation=0)
        self.phase = 'initialization'
        self.last_estimate = None
        f_norm, g_sam_val, initial_fail_num, initial_sample_each, IS_num, FOM_num = self.f_norm, self.g_sam_val, self.initial_fail_num, self.initial_sample_each, self.IS_num, self.FOM_num
        IS_bound_num, IS_bound_on, g_cal_val = self.IS_bound_num, self.IS_bound_on, self.g_cal_val
        feature_num = self.feature_num
        means = self.means
        time1 = time.time()
        legacy_initializer = self._initial_sampling
        research = getattr(self, "research", None)
        if research:
            self.x_fail, origin_sample_num = research.acquire(self, initial_fail_num, initial_sample_each, legacy_initializer)
        else:
            self.x_fail, origin_sample_num = legacy_initializer(initial_fail_num, initial_sample_each)
        self.phase = 'recheck'
        num_mc = self.x_fail.shape[0]
        y, w_pavg, _, _ = self._simulate(self.x_fail)
        self.y_fail = y.reshape(num_mc,1)
        origin_sample_num = self.submitted_samples
        #print(self.y_fail)
        centered_x_fail = self.x_fail - means
        distances = np.sqrt((centered_x_fail * centered_x_fail).sum(-1))
        min_index = distances.argmin()
        min_norm = self.x_fail[min_index, :]
        #min_norm = self.x_fail[abs(self.x_fail-means).sum(-1).argmin(), :]## L1 uses the L1 norm (Manhattan distance) to identify the failed sample closest to the origin.
        if self.configured_proposal_variance is not None:
            variances = self.configured_proposal_variance
        elif feature_num ==18:
            variances = np.abs(means) * 0.004
        elif feature_num ==108:
            variances = np.abs(means) * 0.004
        elif feature_num ==576:
            variances = np.abs(means) * 0.048
        else:
            raise ValueError("This dimension needs a configured MNIS proposal variance")
        research = getattr(self, "research", None)
        if research and research.profile["mode"] == "variant":
            variances = variances * research.profile["proposal"]["std_scale"] ** 2
        cov_matrix = np.diag(variances)
        g_sam_norm = norm_dist(mu=min_norm, var=cov_matrix)
        g_cal_norm = norm_dist(mu=min_norm, var=cov_matrix)
        if self.target_fraction:
            g_sam_norm = g_cal_norm = DefensiveMixture(
                f_norm, g_sam_norm, self.target_fraction, feature_num,
            )
        fail_rate_list = []
        FOM_list = []
        fail_rate_this_round_list = []
        iter_count = 0
        if max_num == None:
            max_reach_flag = True
        else:
            max_reach_flag = max_num is None or self.submitted_samples < max_num
        FOM = 1

        self.phase = 'estimation'
        while strict_budget or ((max_reach_flag and FOM > 0.05) or iter_count < 15):
            if research:
                research.check_draw_limit(self, IS_num)
            self.label_fail = None

            # IS samples
            x_IS = g_sam_norm.sample(n=IS_num)

            if IS_bound_on:
                x_IS = self._IS_bound(x_IS, IS_bound_num)
            num_mc = x_IS.shape[0]
            #print(num_mc)
            if skip_zero_target:
                log_f_IS_val, log_g_IS_val, I_IS_val = self._supported_estimation(x_IS, g_cal_norm)
                if self.target_fraction:
                    self.estimation_records[-1]["from_target"] = g_sam_norm.last_target_mask.copy()
            else:
                y, w_pavg, _, _ = self._simulate(x_IS)
                y_IS = y.reshape(num_mc,1)
                log_f_IS_val, log_g_IS_val, I_IS_val = self._calculate_val(x_IS, y_IS, f_norm, g_cal_norm)

            # the fail_rate calculated only using IS samples of this iteration round
            fail_rate_this_round = self._calculate_fail_rate_this_round(log_f_IS_val, log_g_IS_val, I_IS_val)

            # the real overall fail_rate after this iteration
            fail_rate = self._calculate_fail_rate(fail_rate_this_round, fail_rate_this_round_list)

            fail_rate_this_round_list.append(fail_rate_this_round)
            fail_rate_list.append(fail_rate)

            FOM = self._calculate_FOM(fail_rate_list, FOM_num)
            FOM_list.append(FOM)

            iter_count += 1

            self.last_estimate = dict(pfail=fail_rate, FOM=FOM, samples=self.submitted_samples)
            self._save_result(fail_rate, FOM, self.submitted_samples, time.time()-time1, self.seed)
            print(f"[MNIS] num:{self.submitted_samples}, pfail:{fail_rate}, FOM:{FOM}")
            max_reach_flag = max_num is None or self.submitted_samples < max_num


# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'pilot_fraction': {'type': 'number', 'default': 0.4, 'unit': 'dimensionless', 'description': 'pilot fraction', 'minimum': 0, 'exclusiveMinimum': True, 'maximum': 1, 'exclusiveMaximum': True}, 'center_blend': {'type': 'number', 'default': 0.4, 'unit': 'dimensionless', 'description': 'center blend', 'minimum': 0, 'exclusiveMinimum': False, 'maximum': 1, 'exclusiveMaximum': False}, 'target_fraction': {'type': 'number', 'default': 0.2, 'unit': 'dimensionless', 'description': 'target fraction', 'minimum': 0, 'exclusiveMinimum': False, 'maximum': 1, 'exclusiveMaximum': True}, 'gaussian_std_scale': {'type': 'number', 'default': 1.0, 'unit': 'sigma', 'description': 'gaussian std scale', 'minimum': 0, 'exclusiveMinimum': True}, 'batch_size': {'type': 'integer', 'default': 1000, 'unit': 'count', 'description': 'batch size', 'minimum': 1}}
def create_algorithm(c):
    operation=c['operation']
    paper_settings=c['paper_settings']
    proposal_mode=c['proposal_mode']
    target=c['target']
    research=c['research']
    summary=c['summary']
    recorder=c['recorder']
    means=c['means']
    initial_failures=c['initial_failures']
    initial_batch=c['initial_batch']
    estimation_batch=c['estimation_batch']
    config=c['config']
    options=c['options']
    bounds=c['bounds']
    target_fraction=c['target_fraction']
    if paper_settings:
        proposal_mode = 'target_diagonal'
    variances = target.sigma ** 2 if proposal_mode == 'target_diagonal' else None
    if research and research.profile['mode'] == 'variant' and (not paper_settings) and ('legacy_variance' in research.profile['proposal']):
        variances = np.full(len(means), research.profile['proposal']['legacy_variance'])
    summary['proposal_covariance'] = proposal_mode
    algorithm = MNIS(recorder, target, len(means), means, 0.01, initial_failures, initial_batch, estimation_batch, 13, 0.24, 1, seed=config['seed'], IS_bound_on=False, target=options['target'], operation=operation, initialization_bounds=bounds, proposal_variance=variances, target_fraction=target_fraction)
    return algorithm

def execution_settings(parameters):
    parameters.update(search_rule='target_pilot',formal_batch=parameters['batch_size'])
    return parameters

def validate_budget(parameters,budget):
        if budget < 2:
            raise ValueError('MNIS requires at least two total samples')
        pilot_count = min(budget - 1, max(1, int(round(budget * parameters['pilot_fraction']))))
        remaining = budget - pilot_count
        if remaining == 1 and round(remaining * parameters['target_fraction']) == 1:
            raise ValueError('MNIS formal quota needs a Gaussian sample; increase budget or reduce target_fraction')
