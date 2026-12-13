"""One CPU worker, one active job, and no queued stale motion decisions."""
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from multiprocessing import get_context
from os import getpid
from time import perf_counter
from .enemy_motion_inference import infer_motion, final_predictions


def _ready():
    return {'kind': 'ready', 'worker_pid': getpid()}


def _compute(job):
    started = perf_counter()
    inference = infer_motion(**job['inference'])
    if job.get('forecast_policy','all_candidates')=='nominal_experiment':
        from .final_motion_estimate import select_nominal_physics
        from .main_fire_control import propulsion_predictions
        selected=select_nominal_physics(inference)
        projected={'state':'no_candidate_explains_history','predictions':(),'selection':None}
        if selected:
            projected={'state':'nominal_physics_forecast','predictions':propulsion_predictions(job['world'],inference['target_id'],
                [selected['hypothesis']],job.get('horizon_s',20),dimensions=job['dimensions'],aim_part=job['aim_part']),
                'selection':{k:v for k,v in selected.items() if k!='hypothesis'}}
    elif job.get('forecast_policy','all_candidates')=='all_candidates':
        projected = final_predictions(job['world'], inference, dimensions=job['dimensions'],
                                      aim_part=job['aim_part'], horizon_s=job.get('horizon_s', 20))
    else:raise ValueError('unknown explicit forecast policy')
    return {'kind': 'forecast', 'job_id': job['job_id'], 'worker_pid': getpid(),
            'inference': inference, 'forecast': projected,
            'worker_seconds': perf_counter()-started,
            'input_sent': False, 'weapon_release_authorized': False}


class MotionInferenceWorker:
    """Warm up before accepting camera input; poll() never waits for completion.

    The caller offers the newest snapshot only when idle. Busy offers are
    refused, not queued. Native input backends never enter this process.
    """
    def __init__(self):
        self.executor = ProcessPoolExecutor(max_workers=1, mp_context=get_context('spawn'))
        self.future = None
        self.ready = False
        self.closed = False
        self.last_job_id = -1

    def start(self):
        if self.closed or self.future is not None or self.ready:
            raise ValueError('worker already started or closed')
        self.future = self.executor.submit(_ready)

    def offer(self, job):
        if self.closed:
            raise ValueError('worker is closed')
        if not self.ready or self.future is not None:
            return False
        identity = job['job_id']
        if type(identity) is not int or identity <= self.last_job_id:
            raise ValueError('job identity must increase')
        # ProcessPool pickles asynchronously; freeze the caller's mutable
        # snapshot before it can be replaced by the next telemetry frame.
        frozen = deepcopy(job)
        self.future = self.executor.submit(_compute, frozen)
        self.last_job_id = identity
        return True

    def poll(self):
        if self.future is None or not self.future.done():
            return None
        future, self.future = self.future, None
        result = future.result()  # Completed future only; errors reach caller.
        if result['kind'] == 'ready':
            self.ready = True
        return result

    def close(self):
        if not self.closed:
            self.closed = True
            self.executor.shutdown(wait=True, cancel_futures=True)
            self.future = None

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *unused):
        self.close()
