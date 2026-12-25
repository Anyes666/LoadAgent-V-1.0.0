"""Offline research functions. Pass a feature frame explicitly."""
from pathlib import Path
import json, time
import numpy as np
import pandas as pd

CONFIG = Path(__file__).resolve().parents[1] / "config"
CFG = json.loads((CONFIG / "forecast_v1.json").read_text(encoding="utf-8"))
CONTRACT = json.loads((CONFIG / "booking_v1.json").read_text(encoding="utf-8"))
FEATURES = CONTRACT["feature_columns"]
CAT = CONTRACT["categorical_features"]
PROVINCES = CONTRACT["province_universe"]

def tag(target): return target.removeprefix('y_30m_')

def feature_frame(frame):
    X = frame.loc[:, FEATURES].copy()
    for col in CAT: X[col] = X[col].astype(str)
    assert not any(c.startswith(('y_', 'mask_y_', 'meta_y_')) for c in X)
    assert np.isfinite(X.drop(columns=CAT).to_numpy(dtype=float)).all()
    return X

def metrics(y, p):
    y,p = np.asarray(y,float),np.asarray(p,float)
    if not len(y): return {'n':0,'MAE':None,'RMSE':None,'Bias':None,'WAPE':None}
    assert len(y)==len(p) and np.isfinite(y).all() and np.isfinite(p).all()
    err=p-y
    return {'n':len(y),'MAE':float(np.abs(err).mean()),'RMSE':float(np.sqrt(np.mean(err**2))),
            'Bias':float(err.mean()),'WAPE':float(np.abs(err).sum()/y.sum()) if y.sum()>0 else None}

def pinball(y,p,q):
    e=np.asarray(y)-np.asarray(p)
    return float(np.maximum(q*e,(q-1)*e).mean())

def interval_metrics(y,raw):
    p=np.sort(np.maximum(raw,0),axis=1)
    return {'raw_crossing_rate':float(np.any(np.diff(raw,axis=1)<0,axis=1).mean()),
            'coverage_80':float(((y>=p[:,0])&(y<=p[:,2])).mean()),
            'mean_width':float((p[:,2]-p[:,0]).mean()),
            'pinball_p10':pinball(y,p[:,0],.1),'pinball_p50':pinball(y,p[:,1],.5),
            'pinball_p90':pinball(y,p[:,2],.9),
            'p90_exceedance_rate':float((y>p[:,2]).mean())},p

class Baselines:
    def __init__(self, train, target):
        self.target=target; self.suffix=tag(target)
        self.global_stats={s:float(getattr(train[target],s)()) for s in ('mean','median')}
        self.province={s:train.groupby('X_province_code')[target].agg(s).to_dict() for s in ('mean','median')}
        self.hour={s:train.groupby(['X_province_code','X_hour'])[target].agg(s).to_dict() for s in ('mean','median')}
    def predict(self, f):
        out={'zero':np.zeros(len(f))}
        for minutes in (30,60,120):
            out[f'recent_{minutes}m']=f[f'X_hist_{minutes}m_{self.suffix}_observed'].to_numpy()*(30/minutes)
        for s in ('mean','median'):
            out[f'province_hour_{s}']=np.array([self.hour[s].get((p,h),self.province[s].get(p,self.global_stats[s]))
                                              for p,h in zip(f.X_province_code,f.X_hour)])
        return {k:np.maximum(v,0) for k,v in out.items()}
    def to_dict(self):
        return {'target':self.target,'global':self.global_stats,
                'province':{s:[{'province':str(k),'value':v} for k,v in d.items()] for s,d in self.province.items()},
                'hour':{s:[{'province':str(k[0]),'hour':int(k[1]),'value':v} for k,v in d.items()] for s,d in self.hour.items()}}

def params(device, loss='RMSE', depth=6, lr=.05, iterations=None):
    d=dict(iterations=iterations or CFG['iterations'],depth=depth,learning_rate=lr,loss_function=loss,
           random_seed=CFG['random_seed'],thread_count=CFG['thread_count'],task_type=device,
           one_hot_max_size=CFG['one_hot_max_size'],allow_writing_files=False,verbose=False)
    if device=='GPU': d.update(devices='0',gpu_ram_part=CFG['gpu_ram_part'])
    return d

def fit_model(X,y,V,z,device,loss='RMSE',depth=6,lr=.05,iterations=None,early=True):
    from catboost import CatBoostRegressor
    model=CatBoostRegressor(**params(device,loss,depth,lr,iterations))
    kw={'cat_features':CAT}
    if V is not None:
        kw.update(eval_set=(V,z),use_best_model=True)
        if early: kw['early_stopping_rounds']=CFG['early_stopping_rounds']
    t=time.perf_counter(); model.fit(X,y,**kw)
    return model,time.perf_counter()-t
