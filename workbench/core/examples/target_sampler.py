"""Example upload: draw independently from the declared target distribution."""
import math
import random


def sample_batch(request):
    rng = random.Random(f"{request['seed']}:{request['offset']}")
    params = request["parameters"]
    samples, densities = [], []
    for _ in range(request["count"]):
        sample, log_q = [], 0.0
        for index, (mean, sd) in enumerate(zip(params["means"], params["sigma"])):
            value = rng.gauss(mean, sd)
            if index % 3 == 1:
                while value <= 0:
                    value = rng.gauss(mean, sd)
                log_q -= math.log(0.5 * math.erfc(-mean / (sd * math.sqrt(2))))
            log_q -= 0.5 * ((value - mean) / sd) ** 2 + math.log(sd * math.sqrt(2 * math.pi))
            sample.append(value)
        samples.append(sample)
        densities.append(log_q)
    return {"samples": samples, "log_q": densities}
