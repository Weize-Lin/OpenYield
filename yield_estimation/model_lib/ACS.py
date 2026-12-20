# Current public defaults; JSON may override only these parameters.
DEFAULT_PARAMETERS = {'centers': 128, 'sphere_batch': 128, 'radii': [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0], 'cluster_starts': 5, 'max_clusters': 8, 'per_cluster': 16, 'gaussian_per_round': 512, 'target_per_round': 128}

from ._initialization_bounds import resolve_initialization_bounds
import os
import time
from pathlib import Path
import numpy as np
from yield_estimation.tool.util import write_data2csv, seed_set
from yield_estimation.tool.Distribution.normal_v1 import norm_dist
from yield_estimation.tool.Distribution.gmm_v2 import mixture_gaussian
from yield_estimation.tool.Distribution.multi_cone_cluster import cone_cluster
import mpmath as mp

from ._recorded_algorithm import RecordedAlgorithm

class ACS(RecordedAlgorithm):
    threshold = 3.745662e-09
    _BOUND_FILE_MAP = {
        18: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_18_bound.txt',
        108: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_108_bound.txt',
        576: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_bound_576.txt',
        2304: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_bound_2304.txt'
    }
    def __init__(self,mc_testbench, feature_num, IS_bound_num, IS_bound_on, f_norm, g_cal_val, initial_fail_num, initial_sample_each, IS_num, FOM_num, seed, *, initialization_bounds=None):
        """
            Initialize an instance of the ACS class.
            :param f_norm: The original Monte Carlo distribution object (typically Gaussian), used to generate initial samples.
            :param g_cal_val: The variance value used for constructing the importance sampling distribution during yield estimation.
            :param initial_fail_num: The number of initial failed samples to be collected at the beginning.
            :param initial_sample_each: Number of samples to draw in each initial sampling iteration.
            :param IS_num: Number of samples per iteration in each importance sampling round.
            :param FOM_num: Number of recent failure rates used to compute the Figure of Merit (FOM).
            :param seed: Random seed for reproducibility.
        """
        self.feature_num = feature_num
        self.seed = seed
        self.mc_testbench = mc_testbench
        self.f_norm, self.g_cal_val, self.initial_fail_num, self.initial_sample_each, self.IS_num, \
        self.FOM_num = f_norm, g_cal_val, initial_fail_num, initial_sample_each, IS_num, FOM_num
        self.IS_bound_num = IS_bound_num
        self.IS_bound_on = IS_bound_on
        seed_set(seed)
        bounds = resolve_initialization_bounds(feature_num, initialization_bounds, self._BOUND_FILE_MAP)
        self.up_bounds = bounds[0, :]  
        self.low_bounds = bounds[1, :] 
        self.bound = np.vstack([self.low_bounds, self.up_bounds])
    def save_y_to_txt(self, y, file_path):
        if len(y.shape) != 2 or y.shape[1] != 1:
            raise ValueError("输入的数组不是 n*1 的形状。")
        with open(file_path, 'a') as f:
            np.savetxt(f, y, fmt='%e')
    def indicator(self, y):
        return ~np.isfinite(y) | (y > self.threshold) | (y < 0)

    # Select failed samples from given input x and output y
    def _identify_fail(self, x, y):
        """
            return the failed samples from given x,y only
        """
        label_fail = self.indicator(y).reshape([-1])
        feat_num = self.feature_num
        if label_fail.any():
            x_fail = x[label_fail, :]
            y_fail = y[label_fail, :].reshape([-1, 1])
        else:
            x_fail = np.empty([0,feat_num])
            y_fail = np.empty([0,1])
        return x_fail, y_fail
        
    # Constrain the range of input samples x
    def _IS_bound(self, x, IS_bound_num):
        """
            constrain the area of x
        """
        low_bound_full = np.ones(x.shape) * self.low_bounds * IS_bound_num
        high_bound_full = np.ones(x.shape) * self.up_bounds * IS_bound_num
        x[x < low_bound_full] = low_bound_full[x < low_bound_full]
        x[x > high_bound_full] = high_bound_full[x > high_bound_full]
        return x

   # Build a Gaussian Mixture Model (GMM) from weighted failed samples
    def _construct_mixture_norm(self, weight, x_fail, g_val, labels):
        """
            construct the GMM according to weight of each failed sample x
            Note that: the labels is unused due to the fact that in the paper the ratio induced by the K-means can be divided out...
        """
        # get gmm model
        mix_model = mixture_gaussian(pi=weight, mu=x_fail, var_num=g_val)  # from gmm_v2.py
        return mix_model

    # Compute the weight for each Gaussian component in the GMM
    def _calculate_weight(self, org_norm, x_fail):
        """
            get weights of each normal distribution of the GMM g(x)
        """
        # get gmm ratio (pi)
        mp_exp_broad = np.frompyfunc(mp.exp, 1, 1)#np.frompyfunc is used to convert mpmath functions (like mp.exp and mp.log) into element-wise functions compatible with NumPy arrays.
        log_pdf_each = org_norm.log_pdf(x_fail)  # Calls the log_pdf method of the org_norm object to compute the log-probability density for each failed sample.
        pdf_each = mp_exp_broad(log_pdf_each) # Applies the broadcasted mp.exp function to convert log-probability values into actual probability densities.
        pdf_sum = pdf_each.sum()
        weight = (pdf_each / pdf_sum).astype(np.double)
        return weight

   # Compute log-probabilities and indicator values for importance sampling
    def _calculate_val(self, x, y, f_x, g_x):
        """
            calculate log f(x), log g(x) and I(x)
        """
        log_f_val = f_x.log_pdf(x).reshape([-1])
        log_g_val = g_x.log_pdf(x).reshape([-1])
        I_val = self.indicator(y).reshape([-1])
        return log_f_val, log_g_val, I_val

   # Compute cumulative failure rate up to the current round
    def _calculate_fail_rate(self, fail_rate_this_round, fail_rate_list):
        """
            calculate the overall P_f vias all IS samples  
        """
        fail_rate = (sum(fail_rate_list) + fail_rate_this_round) / (len(fail_rate_list) + 1)
        return fail_rate

   # Compute failure rate P_f for a single round of importance sampling
    def _calculate_fail_rate_this_round(self, log_f_val, log_g_val, I_val):
        """
            calculate P_f in a single IS round
        """
        IS_num = log_f_val.shape[0] 
        w_val = np.exp(log_f_val - log_g_val)

        w_val[(w_val == np.inf)] = 1e290

        fail_rate_this_round = (w_val * I_val).sum() / IS_num
        return fail_rate_this_round

   # Compute Figure of Merit (FOM) as an indicator of estimation stability
    def _calculate_FOM(self, fail_rate_list, FOM_num):
        """
            calculate FOM
        """
        length = len(fail_rate_list)
        assert length >= 1
        if length == 1 or np.mean(fail_rate_list[-FOM_num:]) == 0:
            return 1
        else:
            return np.std(fail_rate_list[-FOM_num:]) / np.mean(fail_rate_list[-FOM_num:])
    
   # Perform initial sampling using a uniform distribution to capture failed samples
    def _initial_sampling(self, initial_fail_num, sample_num_each_sphere):
        """
            pre sampling using uniform distribution
        """
        captured_fail_data_num = 0 
        iter_count = 0
        capture_any_fail_data_flag = False
        feat_num = self.feature_num  # feature number of x
        while captured_fail_data_num < initial_fail_num: 
            new_x = np.random.uniform(low=self.low_bounds, high=self.up_bounds, size=[sample_num_each_sphere, feat_num])
            num_mc = new_x.shape[0]
            new_y = self._simulate(new_x)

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
        
    #Save the data
    def _save_result(self, P_fail, FOM, num, used_time, seed):
        data_info_list = [[P_fail], [FOM], [num], [used_time]]

        write_data2csv(tgt_dir=os.path.join("./results/ACS"), 
                       tgt_name=f"ACS_{self.operation}_{self.feature_num}.csv",
                       head_info=('Pfail', 'FOM', 'num', 'used_time'), 
                       data_info=data_info_list) 


    def _start_paper(self, max_num):
        """Shi2020 thesis Algorithm 3 beta=fI, Algorithm 4 directional groups.

        The chosen equation is explicit; it is not silently replaced by the
        different incremental-weight wording in the following discussion.
        """
        from .paper_common import PaperRuntime, GaussianProposal, sphere_directions, spherical_clusters, balanced_failure_pool, WeightedQuotaGaussianProposal
        from ._recorded_algorithm import AlgorithmBudgetReached
        from yield_estimation.evaluation.research import InitializationInsufficient
        from scipy.special import logsumexp
        s = self.paper_settings
        balanced = s.get('method')=='balanced_mixture'
        r = PaperRuntime(self, max_num, 'acs', s, 'ACS-balanced-mixture_engineering' if balanced else 'Shi2020_thesis_Algorithm3_beta_target_density')
        points, values, labels, found = [], [], [], []
        for radius in s['radii']:
            r.check(s['sphere_batch'], 'initialization')
            x = r.physical(radius*sphere_directions(s['sphere_batch'], self.feature_num, r.initial_rng))
            if not self.f_norm.in_support(x).all():
                raise ValueError('ACS sphere schedule leaves physical target support')
            y, failed = r.measure(x, 'initialization')
            points.extend(x); values.extend(y); labels.extend(failed)
            found.extend(np.flatnonzero(failed)+len(points)-len(x))
            r.emit('sphere', radius=radius, count=len(x), failed=int(failed.sum()))
            if len(found) >= s['centers']:
                break
        selected = found[:s['centers']] if len(found) >= s['centers'] else []
        r.initialize(points, values, labels, selected, dict(radii=s['radii'], component_weight='equal cluster mass; within cluster f' if balanced else 'Algorithm3 beta=fI'))
        if not selected:
            r.finish('sphere_schedule_has_insufficient_failed_centers')
            raise InitializationInsufficient('ACS sphere schedule exhausted before obtaining all centers')
        pool = np.asarray(points)[selected]
        r.recheck(pool)
        if balanced:
            return self._run_balanced(r,pool,s,balanced_failure_pool,WeightedQuotaGaussianProposal)
        try:
            while True:
                r.check(s['formal_batch'], 'estimation')
                centers = r.standardized(pool)
                cluster = spherical_clusters(centers, np.zeros(len(pool)), max(1, round(np.sqrt(len(pool)))),
                                             s['cluster_starts'], r.update_rng)
                log_beta = np.asarray(self.f_norm.log_pdf(pool))
                weights = np.exp(log_beta-logsumexp(log_beta))
                cluster_mass = np.bincount(cluster['labels'], weights=weights)
                r.emit('clustering', pool_size=len(pool), labels=cluster['labels'].tolist(),
                       centers_z=cluster['centers'].tolist(), cluster_mass=cluster_mass.tolist(),
                       starts_executed=cluster['starts_executed'], chosen_start=cluster['chosen_start'],
                       fixed_density_representation='exact_flattening_of_local_and_global_masses')
                proposal = GaussianProposal(self.f_norm, centers, weights)
                record = r.formal(proposal, s['formal_batch'])
                new = record['samples'][record['support'] & record['indicator']]
                pool = new.copy()
                self.x_fail = pool.copy()
                r.emit('pool_update', new_failures=len(new), retained_failed_points=len(pool),
                       old_contributions_recounted=False, old_centers_retained=False,
                       component_weight='Algorithm3 beta=fI', source='Algorithm3 step3 current batch')
                if not len(pool):
                    r.finish('current_batch_has_no_failure_for_next_proposal')
                    return
        except AlgorithmBudgetReached:
            r.finish('next_whole_formal_batch_exceeds_budget')
            raise

    def _run_balanced(self,r,pool,s,build,proposal_type):
        from ._recorded_algorithm import AlgorithmBudgetReached
        pool,weights,groups,info=build(self.f_norm,pool,np.empty((0,self.feature_num)),
            s['max_clusters'],s['per_cluster'],s['cluster_starts'],r.update_rng)
        r.emit('balanced_pool',round=0,**info)
        try:
            while True:
                r.check(s['formal_batch'],'estimation')
                proposal=proposal_type(self.f_norm,r.standardized(pool),weights,
                    s['gaussian_per_round'],s['target_per_round'])
                record=r.formal(proposal,s['formal_batch'])
                labels=proposal.last_component_labels[:s['gaussian_per_round']]-1
                actual=np.bincount(groups[labels],minlength=info['cluster_count'])
                r.emit('balanced_sampling',round=len(self.estimation_records),
                    gaussian_per_cluster=actual.tolist(),target_count=int(record['from_target'].sum()),
                    **info)
                new=record['samples'][record['support'] & record['indicator']]
                pool,weights,groups,info=build(self.f_norm,pool,new,
                    s['max_clusters'],s['per_cluster'],s['cluster_starts'],r.update_rng)
                self.x_fail=pool.copy()
                r.emit('balanced_pool',round=len(self.estimation_records),**info)
        except AlgorithmBudgetReached:
            r.finish('next_whole_formal_batch_exceeds_budget')
            raise

    def start_estimate(self, max_num=100000, *, strict_budget=False):
        """
            call this function to start the yield estimation process,
            and the numerical results will be saved in "./results/HSCS_case*.csv" automatically.
            :param f_norm: the origin MC distribution, usually a Gaussian distribution
            :param initial_sample_each: IS sample number of each Gausian distribution in the GMM g(x)
            :param IS_num: the number of IS samples in each iteration round
            :param initial_fail_num: the number of initial failed sample
            :param initial_sample_each: the number of samples each time during initial sampling
            :param max_gen_times: the max number of IS iterations
            :param g_cal_val: the used variance of importance sampling distribution during yield calculation
            :param FOM_num: the used number of latest fail rates to calculate FOM
        """
        if getattr(self, "paper_settings", None) is not None:
            return self._start_paper(max_num)

        self._budget_setup(max_num, strict_budget)
        f_norm, g_cal_val, initial_fail_num, initial_sample_each, IS_num, FOM_num = self.f_norm, self.g_cal_val, self.initial_fail_num, self.initial_sample_each, self.IS_num, self.FOM_num

        time1 = time.time()
        IS_bound_num, IS_bound_on = self.IS_bound_num, self.IS_bound_on
        legacy_initializer = self._initial_sampling
        research = getattr(self, "research", None)
        if research:
            self.x_fail, origin_sample_num = research.acquire(self, initial_fail_num, initial_sample_each, legacy_initializer)
        else:
            self.x_fail, origin_sample_num = legacy_initializer(initial_fail_num, initial_sample_each)
        num_mc = self.x_fail.shape[0]
        self.phase = "recheck"
        self.y_fail = self._simulate(self.x_fail)
        self.phase = "estimation"

        k = round(np.sqrt(initial_fail_num))
        d = self.x_fail.shape[-1]
        classifier = cone_cluster(cluster_num=k, dim=self.x_fail.shape[-1]) # K-means classifier

        fail_rate_list = []
        FOM_list = []
        fail_rate_this_round_list = []
        iter_count = 0
        FOM=1

        while strict_budget or (((FOM>=0.05)and(iter_count*IS_num+origin_sample_num<max_num)) or (iter_count<20)):
            self._check_budget(IS_num)
            self.label_fail = None # classifier.cluster(self.x_fail)  # not used

            # weights in the gmm of each normal distribution
            weight_list = self._calculate_weight(f_norm, self.x_fail)

            # the g'(x) used for sampling
            mix_gaussian_val = self._construct_mixture_norm(weight_list, self.x_fail, g_cal_val, self.label_fail)

            # IS sampling
            mix_gaussian_val = self._research_proposal(mix_gaussian_val)
            x_IS = mix_gaussian_val.sample(n=IS_num)
            if IS_bound_on:
                 x_IS= self._IS_bound(x_IS, IS_bound_num)
            num_mc = x_IS.shape[0]
            if strict_budget:
                y_IS, log_f_IS_val, log_g_IS_val, I_IS_val = self._estimate_batch(x_IS, mix_gaussian_val)
            else:
                y_IS = self._simulate(x_IS)

            # collect only the failed samples from the IS samples
            new_x_fail, new_y_fail = self._identify_fail(x=x_IS, y=y_IS)
            self.x_fail = np.vstack([self.x_fail, new_x_fail])
            self.y_fail = np.vstack([self.y_fail, new_y_fail])

            # get log f(x), log g(x) and I(x) of IS samples
            if not strict_budget:
                log_f_IS_val, log_g_IS_val, I_IS_val = self._calculate_val(x_IS, y_IS, f_norm, mix_gaussian_val)

            # the fail_rate calculated only using IS samples of this iteration round
            fail_rate_this_round = self._calculate_fail_rate_this_round(log_f_IS_val, log_g_IS_val, I_IS_val)

            # the real overall fail_rate after this iteration
            fail_rate = self._calculate_fail_rate(fail_rate_this_round, fail_rate_this_round_list)

            fail_rate_this_round_list.append(fail_rate_this_round)
            fail_rate_list.append(fail_rate)

            # calculate FOM
            FOM = self._calculate_FOM(fail_rate_list, FOM_num)
            FOM_list.append(FOM)

            iter_count+=1

            counted = self.submitted_samples if strict_budget else iter_count*IS_num+origin_sample_num
            self.last_estimate = dict(pfail=float(fail_rate), FOM=float(FOM), samples=counted)
            self._save_result(fail_rate, FOM, counted, time.time()-time1, self.seed)

            print(f"num:{counted}, pfail:{fail_rate}, FOM:{FOM}")




# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'centers': {'type': 'integer', 'default': 128, 'unit': 'count', 'description': 'centers', 'minimum': 1}, 'sphere_batch': {'type': 'integer', 'default': 128, 'unit': 'count', 'description': 'sphere batch', 'minimum': 1}, 'radii': {'type': 'array', 'default': [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0], 'unit': 'sigma', 'description': 'radii'}, 'cluster_starts': {'type': 'integer', 'default': 5, 'unit': 'count', 'description': 'cluster starts', 'minimum': 1}, 'max_clusters': {'type': 'integer', 'default': 8, 'unit': 'count', 'description': 'max clusters', 'minimum': 1}, 'per_cluster': {'type': 'integer', 'default': 16, 'unit': 'count', 'description': 'per cluster', 'minimum': 1}, 'gaussian_per_round': {'type': 'integer', 'default': 512, 'unit': 'count', 'description': 'gaussian per round', 'minimum': 1}, 'target_per_round': {'type': 'integer', 'default': 128, 'unit': 'count', 'description': 'target per round', 'minimum': 1}}
def create_algorithm(c):
    target=c['target']
    proposal_variance=c['proposal_variance']
    recorder=c['recorder']
    means=c['means']
    initial_failures=c['initial_failures']
    initial_batch=c['initial_batch']
    estimation_batch=c['estimation_batch']
    config=c['config']
    bounds=c['bounds']
    algorithm = ACS(recorder, len(means), 1, False, target, proposal_variance, initial_failures, initial_batch, estimation_batch, 10, config['seed'], initialization_bounds=bounds)
    return algorithm

def execution_settings(parameters):
    parameters.update(method='balanced_mixture',formal_batch=parameters['gaussian_per_round']+parameters['target_per_round'])
    return parameters

def validate_parameters(values):
    from .paper_settings import normalize_paper_settings
    normalize_paper_settings('acs',execution_settings(dict(values)))
