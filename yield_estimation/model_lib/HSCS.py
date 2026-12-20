# Current public defaults; JSON may override only these parameters.
DEFAULT_PARAMETERS = {'centers': 32, 'sphere_batch': 128, 'radii': [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0], 'formal_batch': 64, 'cluster_starts': 5, 'search_batch': 20, 'search_relative_tolerance': 0.05, 'sphere_failure_fraction': 0.05, 'target_fraction': 0.1}

from ._initialization_bounds import resolve_initialization_bounds
import numpy as np  
from pathlib import Path
import torch.nn as nn
from sklearn.cluster import KMeans
import os
import time
from yield_estimation.tool.util import write_data2csv, seed_set
from yield_estimation.tool.Distribution.gmm_v2 import mixture_gaussian
from ._recorded_algorithm import RecordedAlgorithm

class HSCS(RecordedAlgorithm, nn.Module):
    threshold = 3.745662e-09
    _BOUND_FILE_MAP = {
        18: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_18_bound.txt',
        108: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_108_bound.txt',
        576: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_bound_576.txt',
        2304: Path(__file__).resolve().parents[1] / 'bound_lib' / 'model_bound_2304.txt'
    }
    def __init__(self, f_norm, mc_testbench,means, feature_num, g_var_num=1, bound_num=1, IS_sample_num=100,
                       initial_failed_data_num=50, sample_num_each_sphere=1000,
                       max_gen_times=10, ratio=0.1, FOM_num=10, find_MN_sam_num=100, seed=0,
                       IS_bound_num=1, IS_bound_on=True, g_cal_var=1, *, num_rows=None, num_cols=None, initialization_bounds=None, search_origin=None):
        super(HSCS, self).__init__()
        self.num_rows, self.num_cols = num_rows, num_cols
        self.feature_num = feature_num
        self.means = means
        if search_origin is None:
            search_origin = "nominal" if initialization_bounds is not None else "legacy"
        if search_origin not in ("legacy", "nominal"):
            raise ValueError("search_origin must be legacy or nominal")
        self.search_from_nominal = search_origin == "nominal"
        self.mc_testbench = mc_testbench
        self.x_samples = None
        self.y_samples = None

        self.seed = seed
        self.f_norm, self.g_var_num, self.bound_num, self.IS_sample_num, self.initial_failed_data_num, \
        self.sample_num_each_sphere, self.max_gen_times, self.ratio, self.FOM_num,\
        self.find_MN_sam_num = f_norm, g_var_num, bound_num, IS_sample_num, initial_failed_data_num,\
                               sample_num_each_sphere, max_gen_times, ratio, FOM_num, find_MN_sam_num
        self.IS_bound_num, self.IS_bound_on, self.g_cal_var = IS_bound_num, IS_bound_on, g_cal_var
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

    def indicator_func(self,y):
        """
        I(X): if the corresponding  y of sample x is failed, return True, otherwise False.
        """
        return self.indicator(y)

    
    def _IS_bound(self, x, IS_bound_num):
        low_bound_full = np.ones(x.shape) * self.low_bounds * IS_bound_num
        high_bound_full = np.ones(x.shape) * self.up_bounds * IS_bound_num
        x[x<low_bound_full] = low_bound_full[x<low_bound_full]
        x[x>high_bound_full] = high_bound_full[x>high_bound_full]
        return x


    def sample_on_sphere(self, num, dim, radius,IS_bound_num, means,direction = None,IS_bound_on =True):
        if type(direction) == type(None):  # No direction defined, then sample on the whole sphere
            variances = np.abs(means) * 0.01 
            cov_matrix = np.diag(variances)
            x = np.random.multivariate_normal(means, cov_matrix, num)
            if IS_bound_on:  # constrain the bound of IS samples
                x = self._IS_bound(x, IS_bound_num)
            x = self.normr(x) * (radius)
            return x

        else:  # sample on sphere with particular R and dirction
            centroid = radius * direction
            if self.search_from_nominal:
                centroid = self.means + centroid
            total_bounds = self.up_bounds - self.low_bounds
            up_bound = centroid + total_bounds * 0.1
            low_bound = centroid - total_bounds * 0.1

            # to make sure samples drawn within bounds constrain
            if (up_bound > self.up_bounds).any() == True:
                up_bound[(up_bound > self.up_bounds)] = self.up_bounds[(up_bound > self.up_bounds).reshape([-1])] # reshape -1 to handle the size
            if (low_bound < self.low_bounds).any() == True:
                low_bound[(low_bound < self.low_bounds)] = self.low_bounds[(low_bound < self.low_bounds).reshape([-1])]
            if self.search_from_nominal:
                # A search point can sit beyond one face of the box. Move it
                # to that face and sample a one-sided neighbourhood.
                clipped = np.clip(centroid, self.low_bounds, self.up_bounds)
                low_bound = np.maximum(self.low_bounds, clipped - total_bounds * .1)
                up_bound = np.minimum(self.up_bounds, clipped + total_bounds * .1)
            x = np.random.uniform(low=low_bound, high=up_bound, size=[num, self.feature_num])

            return x

    def pre_sampling(self, initial_failed_data_num, sample_num_each_sphere, bound_num, radius_interval=0.3):
        """
            initial sampling using uniform distribution
        """
        feat_num = self.feature_num  # feature number of x
        pre_sampling_num_list = []

        captured_fail_data_num = 0
        iter_count = 0
        capture_any_fail_data_flag = False

        x_samples = None
        failed_x = None

        while captured_fail_data_num < initial_failed_data_num:

            # define sphere radius
            # capture failed samples
            # new_x = sample_sphere(num=sample_num_each_sphere,dim=feat_num,radius=radius) #
            # new_x = self.sample_on_sphere(num=sample_num_each_sphere, dim=feat_num, radius=radius)
            max_radius = self.up_bounds.min()
            radius = ((iter_count+1)*radius_interval) - (((iter_count+1)*radius_interval)//max_radius)*max_radius
            new_x = np.random.uniform(low=bound_num * self.low_bounds, high=bound_num * self.up_bounds, size=[sample_num_each_sphere,feat_num])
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
            pre_sampling_num_list.append(iter_count * sample_num_each_sphere)

        x_samples = x_samples[0:initial_failed_data_num, :]  # discard excess samples
        # initial_sample_total_num = iter_count * sample_num_each_sphere

        return x_samples, pre_sampling_num_list

    def normr(self, x, verticalize=True):
        """
            return the normalized unit direction of sample x
        """
        if verticalize:
            return x / np.sqrt((x*x).sum(axis=-1)).reshape([-1,1])
        else:
            return x / np.sqrt((x * x).sum(axis=-1))

    def get_radius(self, x):
        """
            return the radius of sample x
        """
        diff = x - self.means
        return np.sqrt((diff * diff).sum(axis=-1)).reshape([-1,1])
        #return np.sqrt((x * x).sum(axis=-1)).reshape([-1,1])
    def get_weights(self, x):
        """
            get the weights
        """
        return np.exp(-self.get_radius(x)) / np.exp(-self.get_radius(x).max())

    def weighted_sphere_Kmeans(self, x_samples, k, weights,multi_start_num=5):
        """
            cluster x_samples and return their centroids

            :param x_samples: failed data
            :param k: cluster_num
            :param weights: the weights of x_samples

            :return x_labels: labels of x
            :return now_centroids: centroids of each clusters
            :return new_k: new cluster number
        """
        i = 1
        new_k = k
        now_centroids = KMeans(n_clusters=k, random_state=i).fit(x_samples).cluster_centers_
        now_centroids = self.normr(now_centroids, verticalize=True)
        if_centroids_stable = False

        cluster_steps = 0
        while(if_centroids_stable == False):
            cluster_steps += 1
            if getattr(self, "strict_budget", False) and cluster_steps > 10000:
                raise RuntimeError("HSCS clustering did not stabilize within 10000 iterations")
            last_centroids = now_centroids
            # classify samples
            argmax_matrix = np.dot(x_samples, now_centroids.T) 
            x_labels = argmax_matrix.argmax(axis=-1)

            # update k and remove empty cluster
            k_temp = 0
            x_labels_copy = x_labels.copy()
            for j in range(new_k):
                if (x_labels_copy == j).any():
                    x_labels[x_labels_copy == j] = k_temp
                    k_temp += 1
            new_k = k_temp

            # update centroid
            now_centroids_list = []
            for j in range(new_k):
                x_j = x_samples[(x_labels==j), :].copy()
                weight_j = weights[(x_labels==j), :].copy()
                mu = (x_j * weight_j).sum(axis=0)
                mu = self.normr(mu, verticalize=False)
                now_centroids_list.append(mu)
            now_centroids = np.array(now_centroids_list)

            # if centroids remain unchanged, stop iteration
            if now_centroids.shape == last_centroids.shape:
                if_centroids_stable = (now_centroids == last_centroids).all()

        return x_labels, now_centroids, new_k

    def find_min_norm(self, x_samples, centroids, cluster_num, means,find_MN_sam_num=100): #The point with the minimum norm (typically the shortest distance) in each cluster.
        """
            return the min_norm point of each cluster
        """
        # Search the same failure event and selected cell as the estimate.
        # Earlier read runs searched writes at the last cell; reproduce those
        # historical results from their recorded source revision, not this path.
        search_operation = self.operation
        search_row, search_col = self.read_target
        spend_num = 0
        dim = self.feature_num
        min_norm_points = []


        for j in range(cluster_num): #  k cluster

            R_max = self.get_radius(x_samples).min()
            if not np.isfinite(R_max) or R_max <= 0:
                raise ValueError("HSCS search radius must be positive and finite")
            R_min = 0
            R_thre = (R_max - R_min)*0.05 # threshold
            direction = self.normr(centroids[j, :])

            # start iteration to find min-norm point R
            while (R_max - R_min) >= R_thre:
                spend_num += find_MN_sam_num
                R = (R_max + R_min) / 2
                samples = self.sample_on_sphere(num=find_MN_sam_num, dim=dim, radius=R,means=means,direction=direction,IS_bound_num=1,IS_bound_on =True)
                num_mc = samples.shape[0]
                samples_y = self._simulate(samples, operation=search_operation,
                    target_row=search_row, target_col=search_col)

                if self.indicator_func(samples_y).any():
                    R_max = R
                else:
                    R_min = R

            # save min-norm point R in this cluster
            min_norm_point = R * self.normr(centroids[j, :], verticalize=False)
            if self.search_from_nominal:
                min_norm_point = np.clip(self.means + min_norm_point, self.low_bounds, self.up_bounds)
            min_norm_points.append(min_norm_point)

        # turn list into array
        min_norm_points = np.array(min_norm_points)
        return min_norm_points, spend_num # The output is a 2D array, where each row represents the minimum-norm point of a cluster.
    # spend_num indicates the total number of samples used during the process of finding the minimum-norm points.

    def get_cluster_ratios(self, weights, x_labels, k): # beta
        """
            return the ratio of mixture of each cluster in g(x)
        """
        cluster_ratios = []
        for cluster in range(k):
            beta = weights[(x_labels==cluster),:].sum() / weights.sum()
            cluster_ratios.append(beta)
        cluster_ratios = np.array(cluster_ratios)
        return cluster_ratios

    def _construct_mixture_norm(self, minnorm_point, betas, ratios, g_var_num):
        """
            the labels is unused due to the fact that in the paper the ratio induced by the K-means can be divided out...
        """
    
        means = np.asarray(self.means, dtype=float).reshape(-1)
        if means.shape != (self.feature_num,) or minnorm_point.shape[1] != self.feature_num:
            raise ValueError("HSCS mixture centers must match configured feature_num")
        mean1 = np.vstack([means, minnorm_point])
        pi = np.hstack([ratios, (1-ratios) * betas ])
        mix_model = mixture_gaussian(pi=pi, mu=mean1, var_num=g_var_num)
        return mix_model

    def save_result(self, P_fail, FOM, num, used_time, seed):
        data_info_list = [[P_fail], [FOM], [num], [used_time]]
        write_data2csv(tgt_dir=os.path.join("./results/HSCS"),  
                       tgt_name=f"HSCS_{self.operation}_{self.feature_num}.csv",
                       head_info=('Pfail', 'FOM', 'num', 'used_time'),  
                       data_info=data_info_list)  

    def _calculate_fail_rate_this_round(self, log_f_val, log_g_val, I_val):
        """
            return the fail rate using only samples of this iteration round
            :param log_f_val: log f(x)
            :param log_g_val: log g(x)
            :param I_val:     I(x)
        """
        IS_num = log_f_val.shape[0]
        w_val = np.exp(log_f_val - log_g_val)

        w_val[(w_val == np.inf)] = 1e290

        fail_rate_this_round = (w_val * I_val).sum() / IS_num
        return fail_rate_this_round

    def _calculate_fail_rate(self, fail_rate_this_round, fail_rate_list):
        """
            return the fail rate using all IS samples
        """
        fail_rate = (sum(fail_rate_list) + fail_rate_this_round) / (len(fail_rate_list) + 1)
        return fail_rate

    def _calculate_FOM(self, fail_rate_list, FOM_num):
        length = len(fail_rate_list)
        assert length >= 1
        if length == 1 or np.mean(fail_rate_list[-FOM_num:]) == 0:
            return 1
        else:
            return np.std(fail_rate_list[-FOM_num:]) / np.mean(fail_rate_list[-FOM_num:])

    def _calculate_val(self, x, y, f_x, g_x):
        """
            calculate log f(x), log g(x) and I(x)
        """
        log_f_val = f_x.log_pdf(x).reshape([-1])
        log_g_val = g_x.log_pdf(x).reshape([-1])
        I_val = self.indicator(y).reshape([-1])
        return log_f_val, log_g_val, I_val

   

    def _start_paper(self, max_num):
        """Wu et al. ISPD2016 Sec.3, Algorithms1/2, exact-target mixture.

        Uses the configured failure event for presampling (no replacement of
        the user's threshold by an estimated quantile). Gaussian kernels are
        in process coordinates; the retained target component is the actual
        positive-u0 target, not a nominal Gaussian approximation.
        """
        from .paper_common import (PaperRuntime, GaussianProposal, sphere_directions,
                                   cone_directions, spherical_clusters)
        from ._recorded_algorithm import AlgorithmBudgetReached
        from yield_estimation.evaluation.research import InitializationInsufficient
        from scipy.special import logsumexp
        s = self.paper_settings
        r = PaperRuntime(self, max_num, 'hscs', s, 'Wu2016_Algorithms1_2_exact_target_mixture')
        points, values, labels, found = [], [], [], []
        for radius in s['radii']:
            r.check(s['sphere_batch'], 'initialization')
            x = r.physical(radius*sphere_directions(s['sphere_batch'], self.feature_num, r.initial_rng))
            if not self.f_norm.in_support(x).all():
                raise ValueError('HSCS sphere schedule leaves physical target support')
            y, failed = r.measure(x, 'initialization')
            points.extend(x); values.extend(y); labels.extend(failed)
            found.extend(np.flatnonzero(failed)+len(points)-len(x))
            r.emit('sphere', radius=radius, count=len(x), failed=int(failed.sum()))
            if len(found) >= s['centers'] and failed.mean() >= s['sphere_failure_fraction']:
                break
        selected = found if len(found) >= s['centers'] and np.mean(failed) >= s['sphere_failure_fraction'] else []
        r.initialize(points, values, labels, selected,
            dict(radii=s['radii'], all_inner_and_outer_failures_retained=True,
                 presampling_event='configured failure threshold, not paper example 1-percent quantile'))
        if not selected:
            r.finish('sphere_schedule_has_insufficient_failed_centers')
            raise InitializationInsufficient('HSCS sphere schedule exhausted before its presampling criterion')
        failed_points = np.asarray(points)[selected]
        z = r.standardized(failed_points)
        log_weights = np.asarray(self.f_norm.log_pdf(failed_points))
        weights = np.exp(log_weights-logsumexp(log_weights))
        cluster = spherical_clusters(z, log_weights, max(1, round(np.sqrt(len(z)))),
                                     s['cluster_starts'], r.update_rng)
        self.k = len(cluster['centers'])
        self.x_labels, self.centroids = cluster['labels'], cluster['centers']
        r.emit('clustering', labels=self.x_labels.tolist(), centers_z=self.centroids.tolist(),
               starts_executed=cluster['starts_executed'], chosen_start=cluster['chosen_start'])
        mixture_centers = []
        for label, direction in enumerate(self.centroids):
            members = z[self.x_labels == label]
            upper = float(np.linalg.norm(members, axis=1).min())
            initial_upper = upper
            lower = 0.
            cosine = float(np.min((members/np.linalg.norm(members, axis=1, keepdims=True)) @ direction))
            while upper-lower > s['search_relative_tolerance']*initial_upper:
                r.check(s['search_batch'], 'failure_region_search')
                radius = (upper+lower)/2
                samples_z = radius*cone_directions(s['search_batch'], direction, cosine, r.initial_rng)
                samples = r.physical(samples_z)
                y, failed = r.measure(samples, 'failure_region_search')
                r.emit('cone_search', cluster=label, radius=radius, lower=lower, upper=upper,
                       initial_upper=initial_upper, minimum_cosine=cosine,
                       samples_z=samples_z.tolist(), values=y.tolist(), failed=failed.tolist())
                if failed.any():
                    upper = radius
                else:
                    lower = radius
            mixture_centers.append(direction*upper)
        mixture_centers = np.asarray(mixture_centers)
        # An explicitly charged engineering check, not a claimed extra paper step.
        # The cone-axis approximation may lie on the passing side. Preserve
        # that observation; a valid IS proposal does not require a failed mean.
        r.recheck(r.physical(mixture_centers), require_failure=False)
        betas = np.bincount(self.x_labels, weights=weights, minlength=self.k)
        proposal = GaussianProposal(self.f_norm, mixture_centers, betas, s['target_fraction'])
        r.emit('centers', centers_z=mixture_centers.tolist(), betas=betas.tolist(),
               target_fraction=s['target_fraction'], exact_target_component=True)
        try:
            while True:
                r.formal(proposal, s['formal_batch'])
        except AlgorithmBudgetReached:
            r.finish('next_whole_formal_batch_exceeds_budget')
            raise

    def start_estimate(self, max_num=1000, *, strict_budget=False):
        """
            call this function to start the yield estimation process,
            and the numerical results will be saved in "./results/HSCS_case*.csv" automatically.

            :param f_norm: the origin MC distribution, usually a Gaussian distribution
            :param bound_num: the zooming scale factor of bound of initial sampling area
            :param find_MN_sam_num: number using find MN samples
            :param IS_sample_num: the number of IS samples in each iteration round
            :param initial_failed_data_num: the number of initial failed sample
            :param sample_num_each_sphere: the number of samples each time during initial sampling
            :param IS_sample_num: the number of importance sampling (IS) during each importance sampling iteration
            :param max_gen_times: the max number of IS iterations
            :param g_var_num: the used variance of importance sampling distribution during yield calculation
            :param ratio: how large the ratio of f(x) mixing in g(x) is
            :param FOM_num: the used number of latest fail rates to calculate FOM
        """
        if getattr(self, "paper_settings", None) is not None:
            return self._start_paper(max_num)
        self._budget_setup(max_num, strict_budget)
        f_norm, g_var_num, bound_num, IS_sample_num, initial_failed_data_num, \
        sample_num_each_sphere, ratio, FOM_num, find_MN_sam_num = self.f_norm, self.g_var_num,\
        self.bound_num, self.IS_sample_num, self.initial_failed_data_num, \
        self.sample_num_each_sphere, self.ratio, self.FOM_num, self.find_MN_sam_num
        IS_bound_num, IS_bound_on, g_cal_var = self.IS_bound_num, self.IS_bound_on, self.g_cal_var
        means = self.means
        now_time = time.time()

        # get initial failed samples
        def legacy_initializer(count, batch):
            return self.pre_sampling(count, batch, bound_num)
        research = getattr(self, "research", None)
        if research:
            self.x_samples, pre_sampling_num_list = research.acquire(self, initial_failed_data_num, sample_num_each_sphere, legacy_initializer)
        else:
            self.x_samples, pre_sampling_num_list = legacy_initializer(initial_failed_data_num, sample_num_each_sphere)
        num_mc = self.x_samples.shape[0]
        self.phase = "recheck"
        self.y_samples = self._simulate(self.x_samples)

        self.weights = self.get_weights(self.x_samples)

        # run WS K-means
        self.k = round(np.sqrt(self.x_samples.shape[0]))
        print(f"# k: {self.k}") # cluster num
        cluster_points = self.x_samples - self.means if self.search_from_nominal else self.x_samples
        self.x_labels, self.centroids, self.k = self.weighted_sphere_Kmeans(cluster_points, self.k, self.weights)

        # get min norm points
        self.phase = "failure_region_search"
        min_norm_points, spend_num = self.find_min_norm(self.x_samples, self.centroids, self.k, means,find_MN_sam_num=find_MN_sam_num)

        ratio = ratio
        betas = self.get_cluster_ratios(self.weights, self.x_labels, self.k)  # get the ratios of each cluster

        # the GMM g(x)
        mix_model_val = self._construct_mixture_norm(minnorm_point=min_norm_points, betas=betas, ratios=ratio,
                                                    g_var_num=g_var_num)
        
        mix_model_val = self._research_proposal(mix_model_val)
        FOM = np.inf
        IS_time = 0
        fail_rate_list = []
        FOM_list = []
        fail_rate_this_round_list = []
        total_num = 0
        self.phase = "estimation"
        # start iteration, till fail_rate converges, or Importance sampling times reach pre-defined maximum
        while strict_budget or (((FOM >= 0.05) and (total_num<max_num)) or (IS_time<30)):
            self._check_budget(IS_sample_num)
            IS_time += 1  # IS times
            x_IS = mix_model_val.sample(n=IS_sample_num)  # sample from the GMM g(x)

            if IS_bound_on:  # constrain the bound of IS samples
                x_IS = self._IS_bound(x_IS, IS_bound_num)

            num_mc = x_IS.shape[0]
            if strict_budget:
                y_IS, log_f_IS_val, log_g_IS_val, I_IS_val = self._estimate_batch(x_IS, mix_model_val)
            else:
                y_IS = self._simulate(x_IS)

            if not strict_budget:
                log_f_IS_val, log_g_IS_val, I_IS_val = self._calculate_val(x_IS, y_IS, f_norm, mix_model_val)

            # P_f using IS samples of this round
            fail_rate_this_round = self._calculate_fail_rate_this_round(log_f_IS_val, log_g_IS_val, I_IS_val)

            # the real P_f using all IS samples
            fail_rate = self._calculate_fail_rate(fail_rate_this_round, fail_rate_this_round_list)

            fail_rate_this_round_list.append(fail_rate_this_round)
            fail_rate_list.append(fail_rate)

            # calculate FOM
            FOM = self._calculate_FOM(fail_rate_list, FOM_num)
            FOM_list.append(FOM)

            total_num = self.submitted_samples if strict_budget else pre_sampling_num_list[-1] + IS_time * y_IS.shape[0] + spend_num
            self.last_estimate = dict(pfail=float(fail_rate), FOM=float(FOM), samples=total_num)

            self.save_result(fail_rate, FOM, num=total_num, used_time=time.time() - now_time, seed=self.seed) # save data
            print(f" # Total sample: {total_num}, fail_rate: {fail_rate}, FOM: {FOM}")

        return fail_rate,total_num


# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'centers': {'type': 'integer', 'default': 32, 'unit': 'count', 'description': 'centers', 'minimum': 1}, 'sphere_batch': {'type': 'integer', 'default': 128, 'unit': 'count', 'description': 'sphere batch', 'minimum': 1}, 'radii': {'type': 'array', 'default': [1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0], 'unit': 'sigma', 'description': 'radii'}, 'formal_batch': {'type': 'integer', 'default': 64, 'unit': 'count', 'description': 'formal batch', 'minimum': 1}, 'cluster_starts': {'type': 'integer', 'default': 5, 'unit': 'count', 'description': 'cluster starts', 'minimum': 1}, 'search_batch': {'type': 'integer', 'default': 20, 'unit': 'count', 'description': 'search batch', 'minimum': 1}, 'search_relative_tolerance': {'type': 'number', 'default': 0.05, 'unit': 'dimensionless', 'description': 'search relative tolerance', 'minimum': 0, 'exclusiveMinimum': True}, 'sphere_failure_fraction': {'type': 'number', 'default': 0.05, 'unit': 'dimensionless', 'description': 'sphere failure fraction', 'minimum': 0, 'exclusiveMinimum': True}, 'target_fraction': {'type': 'number', 'default': 0.1, 'unit': 'dimensionless', 'description': 'target fraction', 'minimum': 0, 'exclusiveMinimum': True, 'maximum': 1, 'exclusiveMaximum': True}}
def create_algorithm(c):
    target=c['target']
    proposal_variance=c['proposal_variance']
    summary=c['summary']
    recorder=c['recorder']
    means=c['means']
    initial_failures=c['initial_failures']
    initial_batch=c['initial_batch']
    estimation_batch=c['estimation_batch']
    config=c['config']
    bounds=c['bounds']
    rows=c['rows']
    cols=c['cols']
    search_origin = config.get('hscs_search_origin', 'legacy')
    algorithm = HSCS(target, recorder, means, len(means), g_var_num=proposal_variance, IS_sample_num=estimation_batch, initial_failed_data_num=initial_failures, sample_num_each_sphere=initial_batch, find_MN_sam_num=1, seed=config['seed'], IS_bound_on=False, num_rows=rows, num_cols=cols, initialization_bounds=bounds, search_origin=search_origin)
    summary['search_origin'] = search_origin
    return algorithm

def execution_settings(parameters):
    pass
    return parameters

def validate_parameters(values):
    from .paper_settings import normalize_paper_settings
    normalize_paper_settings('hscs',execution_settings(dict(values)))
