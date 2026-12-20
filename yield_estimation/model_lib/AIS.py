# Current public defaults; JSON may override only these parameters.
DEFAULT_PARAMETERS = {'centers': 128, 'sphere_batch': 128, 'radii': [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0], 'gaussian_std_scale': 0.5, 'gaussian_per_center': 4, 'target_per_round': 128}

from ._initialization_bounds import resolve_initialization_bounds
import numpy as np
import torch
import pandas as pd
import os
from pathlib import Path
import time
from yield_estimation.tool.util import write_data2csv, seed_set
from yield_estimation.tool.Distribution.normal_v1 import norm_dist
from yield_estimation.tool.Distribution.gmm_v2 import mixture_gaussian
import torch.nn as nn
from ._recorded_algorithm import RecordedAlgorithm

class AIS(RecordedAlgorithm, nn.Module):
    threshold = 3.745662e-09
    _BOUND_FILE_MAP = {
        18: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_18_bound.txt',
        108: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_108_bound.txt',
        576: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_bound_576.txt',
        2304: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_bound_2304.txt'
    }
    # Constructor for AIS class, used to initialize an instance
    def __init__(self, f_norm, mc_testbench, IS_bound_num, IS_bound_on, feature_num, g_cal_num=1, origin_sam_bound_num=1, initial_failed_data_num=100,
                       num_generate_each_norm=1, sample_num_each_sphere=50, max_gen_times=10,
                       FOM_num=10, spherical_presample_radius=0.1, spherical_presample_step=0.1,seed=0, *, initialization_bounds=None):
        '''
        g_cal_num: Number of IS samples per Gaussian component in the GMM.
        origin_sam_bound_num: Scaling factor for initial sampling region.
        initial_failed_data_num: Number of initial failed samples.
        num_generate_each_norm: Number of IS samples per Gaussian in GMM.
        sample_num_each_sphere: Number of samples in each hypersphere sampling step.
        spherical_presample_radius: Initial radius for hypersphere sampling.
        spherical_presample_step: Radius step size for hypersphere sampling.
        '''
        super(AIS, self).__init__()
        self.mc_testbench = mc_testbench
        self.feature_num = feature_num
        self.max_gen_times = max_gen_times
        self.IS_bound_num = IS_bound_num
        self.IS_bound_on = IS_bound_on
        self.spherical_presample_radius = spherical_presample_radius
        self.spherical_presample_step = spherical_presample_step
        self.x_samples = None
        self.y_samples = None
        self.f_norm, self.g_cal_num, self.origin_sam_bound_num, self.initial_failed_data_num, \
        self.num_generate_each_norm, self.sample_num_each_sphere,  \
        self.FOM_num = f_norm, g_cal_num, origin_sam_bound_num, initial_failed_data_num, \
        num_generate_each_norm, sample_num_each_sphere, FOM_num
        self.seed = seed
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
    # Save the simulation result to CSV
    def save_result(self, P_fail, FOM, num, used_time, seed):
            data_info_list = [[P_fail], [FOM], [num], [used_time]]
            write_data2csv(tgt_dir=os.path.join("./results/AIS"),  
                           tgt_name=f"AIS_{self.operation}_{self.feature_num}.csv",
                           head_info=('Pfail', 'FOM', 'num', 'used_time'),  
                           data_info=data_info_list)  # 信息

    # Indicator function: determines whether a sample is failed based on y and threshold
    def indicator_func(self,y):
        """
            I(X): if the corresponding  y of sample x is failed, return True, otherwise False.
        """
        return self.indicator(y)

    def _IS_bound(self, x, IS_bound_num):
        """
            constrain the area of x
        """
        low_bound_full = np.ones(x.shape) * self.low_bounds * IS_bound_num
        high_bound_full = np.ones(x.shape) * self.up_bounds * IS_bound_num
        x[x < low_bound_full] = low_bound_full[x < low_bound_full]
        x[x > high_bound_full] = high_bound_full[x > high_bound_full]
        return x


    def pre_sampling(self, initial_failed_data_num, sample_num_each_sphere, radius_interval=0.1, origin_sam_bound_num=1):
        """
            initial sampling
        """
        feat_num = self.feature_num  # feature number of x
        captured_fail_data_num = 0
        iter_count = 0
        capture_any_fail_data_flag = False

        x_samples = None

        while captured_fail_data_num < initial_failed_data_num:

            # define sphere radius
            max_radius = self.up_bounds.min()
            radius = ((iter_count+1)*radius_interval) - (((iter_count+1)*radius_interval)//max_radius)*max_radius

            # capture failed samples
            # new_x = sample_sphere(num=sample_num_each_sphere,dim=feat_num,radius=radius)
            new_x = np.random.uniform(low=origin_sam_bound_num * self.low_bounds, high=origin_sam_bound_num * self.up_bounds, size=[sample_num_each_sphere,feat_num])
            num_mc = new_x.shape[0]
            new_y = self._simulate(new_x)

            y_labels = self.indicator_func(new_y).reshape([-1])

            if y_labels.any() == True:
                failed_x = new_x[y_labels]

                if capture_any_fail_data_flag == False:
                    x_samples = failed_x
                else:
                    x_samples = np.vstack([x_samples,failed_x])

                capture_any_fail_data_flag = True
                captured_fail_data_num += failed_x.shape[0]

            iter_count += 1
            print(iter_count, radius, y_labels.any())

        x_samples = x_samples[0:initial_failed_data_num, :]  # discard excessive samples
        initial_sample_total_num = iter_count * sample_num_each_sphere

        return x_samples, initial_sample_total_num
    
    def calculate_weights(self, log_f_val, log_g_val, I_val):
        """
            calculate weights
        """
        weight_list = np.exp(log_f_val - log_g_val) * I_val
        return weight_list

    def _calculate_fail_rate(self, weight_sum_list, N):
        """
            calculate the overall P_f
        """
        fail_rate = sum(weight_sum_list) / N / len(weight_sum_list)
        return fail_rate
     
    # Compute Figure of Merit (FOM)
    def _calculate_FOM(self, fail_rate_list, FOM_num):
        length = len(fail_rate_list)
        assert length >= 1
        if length == 1 or np.mean(fail_rate_list[-FOM_num:]) == 0:
            return 1
        else:
            return np.std(fail_rate_list[-FOM_num:]) / np.mean(fail_rate_list[-FOM_num:])

    # Calculate log f(x), log g(x), and indicator I(x)
    def _calculate_val(self, x, y, f_x, g_x):
        """
            calculate log f(x), log g(x) and I(x)
            
        """
        log_f_val = f_x.log_pdf(x).reshape([-1])
        log_g_val = g_x.log_pdf(x).reshape([-1])
        I_val = self.indicator(y).reshape([-1])
        return log_f_val, log_g_val, I_val  
    def resampling(self, x, y, weight_list, data_num):
        """
            resamples according to weight_list
        """
        if sum(weight_list) != 0:
            weight_list = weight_list / sum(weight_list)
            weight_list = weight_list.astype(np.float64)

           # Uniform sampling
            new_weight_list = np.round(weight_list * data_num).astype(int)
            sample_index = []
            for idx, i in enumerate(new_weight_list):
                for j in range(i):
                    sample_index.append(idx)
            sample_index = np.array(sample_index)
            x_samples = x[sample_index,:]
            y_samples = y[sample_index,:]

        else:
            x_samples = x
            y_samples = y

        return x_samples, y_samples

     # Resampling with log-weight ranking
    def resampling_new(self, x, y, log_f, log_g, I, data_num):
        """
            resamples according to weight_list
        """

        sample_index = np.arange(I.shape[0])[I==1]
        x = x[sample_index]
        y = y[sample_index]
        log_f = log_f[sample_index]
        log_g = log_g[sample_index]

        weight_list = (log_f - log_g)
        sample_index = np.argsort(-weight_list)[:data_num]
        x_samples = x[sample_index,:]
        y_samples = y[sample_index,:]

        return x_samples, y_samples

    def _construct_mixture_norm(self, minnorm_point, betas, g_var_num):
        """
            the labels is unused due to the fact that in the paper the ratio induced by the K-means can be divided out...
        """
        mean = minnorm_point
        pi = betas
        mix_model = mixture_gaussian(pi=pi, mu=mean, var_num=g_var_num)
        return mix_model

   # Algorithm Workflow (Importance Sampling + Adaptive GMM)

    def _start_paper(self, max_num):
        """Xiao Shi 2020 thesis, Ch.2 Algorithm 1, resampling branch (R-AIS)."""
        from .paper_common import (PaperRuntime, GaussianProposal, sphere_directions,
                                   QuotaGaussianProposal, systematic_resample)
        from ._recorded_algorithm import AlgorithmBudgetReached
        from yield_estimation.evaluation.research import InitializationInsufficient
        from scipy.special import logsumexp
        s = self.paper_settings
        mixture = s.get('method') == 'r_mixture'
        r = PaperRuntime(self, max_num, 'ais', s, 'AIS-R-mixture_engineering' if mixture else 'Shi2020_thesis_Algorithm1_resampling')
        points, values, labels, found = [], [], [], []
        for radius in s['radii']:
            r.check(s['sphere_batch'], 'initialization')
            x = r.physical(radius*sphere_directions(s['sphere_batch'], self.feature_num, r.initial_rng))
            if not self.f_norm.in_support(x).all():
                raise ValueError('AIS sphere schedule leaves physical target support')
            y, failed = r.measure(x, 'initialization')
            points.extend(x); values.extend(y); labels.extend(failed)
            found.extend(np.flatnonzero(failed)+len(points)-len(x))
            r.emit('sphere', radius=radius, count=len(x), failed=int(failed.sum()))
            if len(found) >= s['centers']:
                break
        selected = found[:s['centers']] if len(found) >= s['centers'] else []
        r.initialize(points, values, labels, selected, dict(radii=s['radii'], selected_pool_size=len(selected)))
        if not selected:
            r.finish('sphere_schedule_has_insufficient_failed_centers')
            raise InitializationInsufficient('AIS sphere schedule exhausted before obtaining all centers')
        centers = r.standardized(np.asarray(points)[selected])
        r.recheck(r.physical(centers))
        try:
            while True:
                proposal = (QuotaGaussianProposal(self.f_norm, centers, s['gaussian_per_center'],
                            s['target_per_round'], s['gaussian_std_scale']) if mixture else GaussianProposal(self.f_norm, centers))
                record = r.formal(proposal, s['formal_batch'] if mixture else len(centers), per_component=not mixture)
                log_weights = np.where(record['indicator'], record['log_f']-record['log_g'], -np.inf)
                normalizer = logsumexp(log_weights)
                if not np.isfinite(normalizer):
                    r.finish('no_failure_contribution_for_resampling')
                    return self.last_estimate
                probabilities = np.exp(log_weights-normalizer)
                indices = (systematic_resample(probabilities, len(centers), r.update_rng) if mixture else
                           r.update_rng.choice(len(centers), len(centers), replace=True, p=probabilities))
                previous = centers.copy()
                centers = r.standardized(record['samples'][indices])
                self.x_samples = r.physical(centers)
                if mixture:
                    norms = np.linalg.norm(centers,axis=1)
                    r.emit('mixture_diagnostics',round=len(self.estimation_records),
                           unique_centers=len(np.unique(centers,axis=0)),max_selection_probability=float(probabilities.max()),
                           contribution_ess=float(1/np.sum(probabilities**2)),
                           round_largest_contribution_fraction=float(probabilities.max()),
                           center_norm_min=float(norms.min()),center_norm_median=float(np.median(norms)),center_norm_max=float(norms.max()),
                           resampling='systematic',centers_scope='after_update')
                r.emit('resampling', selected_indices=indices.tolist(), probabilities=probabilities.tolist(),
                       centers_z=centers.tolist(), actual_center_change=not np.array_equal(centers, previous),
                       old_contributions_recounted=False)
        except AlgorithmBudgetReached:
            r.finish('next_whole_formal_batch_exceeds_budget')
            raise

    def start_estimate(self, max_num=1000000, *, strict_budget=False):
        """
            call this function to start the yield estimation process,
            and the numerical results will be saved in "./results/ACS_case*.csv" automatically.

            :param f_norm: the origin MC distribution, usually a Gaussian distribution
            :param num_generate_each_norm: IS sample number of each Gausian distribution in the GMM g(x) 
            :param origin_sam_bound_num: the zooming scale factor of bound of initial sampling area
            :param initial_failed_data_num: the number of initial failed sample
            :param sample_num_each_sphere: the number of samples each time during initial sampling
            :param FOM_num: the used number of latest fail rates to calculate FOM
        """
        if getattr(self, "paper_settings", None) is not None:
            return self._start_paper(max_num)
        self._budget_setup(max_num, strict_budget)
        f_norm, g_cal_num,  initial_failed_data_num, FOM_num =  self.f_norm, self.g_cal_num,  self.initial_failed_data_num, self.FOM_num
        IS_bound_num, IS_bound_on = self.IS_bound_num, self.IS_bound_on
        sample_num_each_sphere = self.sample_num_each_sphere
        origin_sam_bound_num = self.origin_sam_bound_num
        num_generate_each_norm = self.num_generate_each_norm
        sample_num_each_sphere = self.sample_num_each_sphere
        # get initial failure data
        def legacy_initializer(count, batch):
            return self.pre_sampling(count, batch, origin_sam_bound_num=origin_sam_bound_num)
        research = getattr(self, "research", None)
        if research:
            self.x_samples, initial_sample_total_num = research.acquire(self, initial_failed_data_num, sample_num_each_sphere, legacy_initializer)
        else:
            self.x_samples, initial_sample_total_num = legacy_initializer(initial_failed_data_num, sample_num_each_sphere)

        num_mc = self.x_samples.shape[0]
        self.phase = "recheck"
        self.y_samples = self._simulate(self.x_samples)
        self.phase = "estimation"

        fail_rate_list = []
        FOM_list = []
        data_num_list = []
        weight_sum_list = []
        FOM_metric = np.inf
        gen_time = 0
        gen_data_num = initial_failed_data_num  # number of data to generate, equal to initial failed data num
        now_time = time.time()

        sample_data_num = 0
      
        while strict_budget or ((sample_data_num<max_num) and (FOM_metric >= 0.05) or (gen_time<35)):
            self._check_budget(num_generate_each_norm * initial_failed_data_num)
            gen_time += 1 # IS time
            x_fail_num = self.x_samples.shape[0]
            # g(x) for IS sampling  
            norm_mixture = self._construct_mixture_norm(minnorm_point=self.x_samples, betas=np.ones([x_fail_num])/x_fail_num,
                                                         g_var_num=g_cal_num)
            # generate new samples from g(x)
            norm_mixture = self._research_proposal(norm_mixture)
            IS_x_samples = norm_mixture.sample(n=num_generate_each_norm * initial_failed_data_num)

            '''
           If you currently have initial_failed_data_num failed samples, they will each be used as a component center in the GMM (i.e., each point generates a Gaussian component).
            So the entire GMM will consist of initial_failed_data_num Gaussian distributions.
            '''
            if IS_bound_on:
                 IS_x_samples= self._IS_bound(IS_x_samples, IS_bound_num)
            num_mc = IS_x_samples.shape[0]
            if strict_budget:
                IS_y_samples, log_f_val, log_g_val, I_val = self._estimate_batch(IS_x_samples, norm_mixture)
            else:
                IS_y_samples = self._simulate(IS_x_samples)

            #  Compute log f(x), log g(x)和I(x)
            if not strict_budget:
                log_f_val, log_g_val, I_val = self._calculate_val(IS_x_samples, IS_y_samples, f_norm, norm_mixture)
            # calculate the weight of each x
            weight_list = self.calculate_weights(log_f_val, log_g_val, I_val)
            #print(weight_list)
            weight_sum_list.append(sum(weight_list))

            # calculate the overall P_f
            fail_rate = self._calculate_fail_rate(weight_sum_list, N=num_mc)
            # Count every draw, including num_generate_each_norm > 1.
            fail_rate_list.append(fail_rate)

            # calculate FOM
            FOM_metric = self._calculate_FOM(fail_rate_list, FOM_num)
            FOM_list.append(FOM_metric)
           # Metropolis-Hastings resampling (parameter tuning)
            #MH_spend_times += gx.AIS_MH_Resample(weight=weight_list, pi_x=self.f_norm)

            log_f_val_origin, log_g_val_origin, I_val_origin = self._calculate_val(self.x_samples, self.y_samples, f_norm, norm_mixture)
            origin_weight_list = self.calculate_weights(log_f_val_origin, log_g_val_origin, I_val_origin)

            sample_data_num = self.submitted_samples if strict_budget else initial_sample_total_num + gen_time * num_mc  # The total number of failure samples is the sum of initial sampling cost and total resampling cost.
            self.x_samples, self.y_samples = self.resampling_new(x=np.vstack([self.x_samples, IS_x_samples]),
                                                                y=np.vstack([self.y_samples, IS_y_samples]),
                                                                log_f=np.concatenate([log_f_val_origin,log_f_val],axis=0),
                                                                log_g=np.concatenate([log_g_val_origin,log_g_val],axis=0),
                                                                I=np.concatenate([I_val_origin,I_val],axis=0),
                                                                data_num=gen_data_num
                                                                 )
            
            data_num_list.append(sample_data_num)
            # save metric & data sampled number
            used_time = time.time() - now_time
            self.last_estimate = dict(pfail=float(fail_rate), FOM=float(FOM_metric), samples=sample_data_num)
            self.save_result(fail_rate, FOM_metric, num=sample_data_num, used_time=time.time() - now_time, seed=self.seed)
            print(f"[AIS] # already sample {sample_data_num} data, fail_rate: {fail_rate}, FOM: {FOM_metric}")

        return fail_rate, sample_data_num, FOM_metric, used_time



# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'centers': {'type': 'integer', 'default': 128, 'unit': 'count', 'description': 'centers', 'minimum': 1}, 'sphere_batch': {'type': 'integer', 'default': 128, 'unit': 'count', 'description': 'sphere batch', 'minimum': 1}, 'radii': {'type': 'array', 'default': [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0], 'unit': 'sigma', 'description': 'radii'}, 'gaussian_std_scale': {'type': 'number', 'default': 0.5, 'unit': 'sigma', 'description': 'gaussian std scale', 'minimum': 0, 'exclusiveMinimum': True}, 'gaussian_per_center': {'type': 'integer', 'default': 4, 'unit': 'count', 'description': 'gaussian per center', 'minimum': 1}, 'target_per_round': {'type': 'integer', 'default': 128, 'unit': 'count', 'description': 'target per round', 'minimum': 1}}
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
    algorithm = AIS(target, recorder, 1, False, len(means), g_cal_num=proposal_variance, initial_failed_data_num=initial_failures, num_generate_each_norm=estimation_batch // initial_failures, sample_num_each_sphere=initial_batch, seed=config['seed'], initialization_bounds=bounds)
    return algorithm

def execution_settings(parameters):
    parameters.update(method='r_mixture',formal_batch=parameters['centers']*parameters['gaussian_per_center']+parameters['target_per_round'])
    return parameters

def validate_parameters(values):
    from .paper_settings import normalize_paper_settings
    normalize_paper_settings('ais',execution_settings(dict(values)))
