"""One outstanding tactical computation, no input backend in the worker."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy


class TacticalWorker:
    def __init__(self, controller):
        self.controller=controller
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='wows-tactics')
        self.future=None;self.closed=False;self.submitted=0;self.completed=0

    def submit(self,frame,now,now_utc=None,motion_sample=None,execution_feedback=None):
        if self.closed:raise ValueError('tactical worker closed')
        if self.future is not None:return False
        # Runtime must consume/execute this result before submitting the next
        # frame. Thus prepare and execute cannot mutate support/feedback together.
        options={} if motion_sample is None else {'motion_sample':motion_sample}
        if getattr(self.controller,'independent_controls',False):options['resource_state']=self.controller.resource_snapshot()
        if execution_feedback is not None:options['execution_feedback']=execution_feedback
        self.future=self.pool.submit(self.controller.prepare,deepcopy(frame),now,now_utc,planning_only=True,**options)
        self.submitted+=1
        return True

    def poll(self):
        if self.future is None or not self.future.done():return None
        future,self.future=self.future,None
        result=future.result();self.completed+=1
        return result

    def close(self):
        self.closed=True
        self.pool.shutdown(wait=True,cancel_futures=True)
        self.future=None
