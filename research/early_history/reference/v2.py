"""Offline research functions. Pass a feature frame explicitly."""
from pathlib import Path
import json, time
import numpy as np
import pandas as pd

CONFIG = Path(__file__).resolve().parents[1] / "config"
CFG = json.loads((CONFIG / "forecast_v2.json").read_text(encoding="utf-8"))
CONTRACT = json.loads((CONFIG / "booking_v1.json").read_text(encoding="utf-8"))
FEATURES = CONTRACT["feature_columns"]
CAT = CONTRACT["categorical_features"]
PROVINCES = CONTRACT["province_universe"]

def tag(t):return t.removeprefix('y_30m_')
def valid(f,target):
 return f.loc[f[CONTRACT['target_mask_columns'][target]]&f[target].notna()].copy().reset_index(drop=True)
def Xframe(f,lib='cat'):
 X=f[FEATURES].copy()
 X['X_province_code']=X.X_province_code.astype(str)
 if lib=='lgbm':X['X_province_code']=pd.Categorical(X.X_province_code,categories=PROVINCES)
 assert np.isfinite(X.drop(columns=CAT).to_numpy(float)).all()
 return X

def metrics(y,p):
 y=np.asarray(y,float);p=np.asarray(p,float)
 assert len(y)==len(p) and np.isfinite(y).all() and np.isfinite(p).all()
 if not len(y):return {'n':0,'MAE':None,'RMSE':None,'Bias':None,'WAPE':None,'sum_abs_error':0.,'sum_sq_error':0.,'sum_error':0.,'sum_actual':0.}
 e=p-y;a=float(abs(e).sum());q=float((e*e).sum());s=float(e.sum());total=float(y.sum())
 return {'n':len(y),'MAE':a/len(y),'RMSE':float(np.sqrt(q/len(y))),'Bias':s/len(y),'WAPE':a/total if total>0 else None,'sum_abs_error':a,'sum_sq_error':q,'sum_error':s,'sum_actual':total}

def pooled(rows):
 n=sum(r['n'] for r in rows);a=sum(r['sum_abs_error'] for r in rows);q=sum(r['sum_sq_error'] for r in rows);e=sum(r['sum_error'] for r in rows);y=sum(r['sum_actual'] for r in rows)
 return {'n':n,'MAE':a/n,'RMSE':float(np.sqrt(q/n)),'Bias':e/n,'WAPE':a/y if y>0 else None}

class Baselines:
 def __init__(self,f,target):
  self.target=target
  self.global_mean=float(f[target].mean());self.global_median=float(f[target].median())
  self.prov=f.groupby('X_province_code')[target].agg(['mean','median']).to_dict('index')
  self.hour=f.groupby(['X_province_code','X_hour'])[target].agg(['mean','median','size']).to_dict('index')
 def predict(self,f):
  p={k:[] for k in ['province_hour_mean','province_hour_median','shrunken_hour_mean']}
  for province,hour in zip(f.X_province_code.astype(str),f.X_hour):
   fallback=self.prov.get(province,{'mean':self.global_mean,'median':self.global_median})
   cell=self.hour.get((province,int(hour)),{**fallback,'size':0})
   p['province_hour_mean'].append(cell['mean']);p['province_hour_median'].append(cell['median'])
   p['shrunken_hour_mean'].append((cell['size']*cell['mean']+10*fallback['mean'])/(cell['size']+10))
  p={k:np.array(v,float) for k,v in p.items()}
  p['zero']=np.zeros(len(f));p['recent_60m']=f[f'X_hist_60m_{tag(self.target)}_observed'].to_numpy(float)*.5
  return p
def subset_scores(f,target,pred,training,context):
 y=f[target].to_numpy(float);positive=training[training[target]>0]
 global_peak=float(positive[target].quantile(.9)) if len(positive) else float('inf')
 peaks=positive.groupby('X_province_code')[target].quantile(.9).to_dict()
 threshold=np.array([peaks.get(x,global_peak) for x in f.X_province_code])
 masks={'all':np.ones(len(f),bool),'nonzero':y>0,'zero':y==0,'peak':y>=threshold,'north7':f.X_province_code.isin(['15','21','62','64','22','23','63']).to_numpy()}
 rows=[]
 for method,p in pred.items():
  for subset,mask in masks.items():rows.append({**context,'target':target,'method':method,'subset':subset,**metrics(y[mask],p[mask])})
 return rows
