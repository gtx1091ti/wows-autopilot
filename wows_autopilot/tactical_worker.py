"""One outstanding tactical computation, no input backend in the worker."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import time


class TacticalWorker:
    def __init__(self, controller, clock=time.monotonic):
        self.controller=controller
        self.clock=clock
        self._timing=None
        self.last_timing=None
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
        start=self.clock()
        snapshot=deepcopy(frame)
        stamp=self._timing={'source_frame':frame.get('sequence'),'copy_started':start,'queued':self.clock()}
        def plan():
            stamp['started']=self.clock()
            try:
                return self.controller.prepare(snapshot,now,now_utc,planning_only=True,**options)
            finally:
                stamp['finished']=self.clock()
        self.future=self.pool.submit(plan)
        self.submitted+=1
        return True

    def poll(self):
        if self.future is None or not self.future.done():return None
        future,self.future=self.future,None
        stamp,self._timing=self._timing,None
        self.last_timing=None
        if stamp and 'finished' in stamp:
            self.last_timing=dict(source_frame=stamp['source_frame'],
                copy_ms=round(1000*(stamp['queued']-stamp['copy_started']),2),
                queue_ms=round(1000*(stamp['started']-stamp['queued']),2),
                planning_ms=round(1000*(stamp['finished']-stamp['started']),2),
                poll_ms=round(1000*(self.clock()-stamp['finished']),2))
        result=future.result();self.completed+=1
        return result

    def close(self):
        self.closed=True
        self.pool.shutdown(wait=True,cancel_futures=True)
        self.future=None
