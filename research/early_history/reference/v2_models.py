from .v2 import CFG, Xframe, FEATURES, CAT, np
import lightgbm as lgb
from catboost import CatBoostRegressor

class Model:
 def __init__(self,method,device='cpu'):
  self.method=method;self.device=device;self.models={};self.scale=1.;self.constant_probability=None
 def _lgb_params(self,objective):
  d=dict(objective=objective,n_estimators=CFG['n_estimators'],learning_rate=CFG['learning_rate'],num_leaves=CFG['num_leaves'],max_depth=-1,
   min_child_samples=CFG['min_child_samples'],reg_lambda=CFG['reg_lambda'],verbosity=-1,n_jobs=CFG['threads'],random_state=CFG['seed'],device_type=self.device,
   max_bin=63,subsample=1.,colsample_bytree=1.)
  if self.device=='cpu':d.update(deterministic=True,force_col_wise=True)
  return d
 def fit(self,f,target,weights=None):
  self.target=target;y=f[target].to_numpy(float);w=np.ones(len(y)) if weights is None else np.asarray(weights,float)
  self.scale=max(float(np.average(y,weights=w)),1e-6)
  z=y/self.scale
  if self.method.startswith('cat'):
   X=Xframe(f);loss='MAE' if self.method=='cat_mae' else 'RMSE'
   m=CatBoostRegressor(iterations=CFG['n_estimators'],depth=CFG['cat_depth'],learning_rate=CFG['learning_rate'],loss_function=loss,
       thread_count=CFG['threads'],random_seed=CFG['seed'],one_hot_max_size=32,verbose=False,allow_writing_files=False,task_type='CPU')
   m.fit(X,z,cat_features=CAT,sample_weight=w);self.models['regressor']=m
  elif self.method=='hurdle_gamma':
   X=Xframe(f,'lgbm');occ=(y>0).astype(int)
   if len(np.unique(occ))==1:self.constant_probability=float(occ[0])
   else:
    c=lgb.LGBMClassifier(**self._lgb_params('binary'));c.fit(X,occ,sample_weight=w,categorical_feature=CAT);self.models['classifier']=c
   if occ.sum():
    m=lgb.LGBMRegressor(**self._lgb_params('gamma'));m.fit(X.loc[occ==1],z[occ==1],sample_weight=w[occ==1],categorical_feature=CAT);self.models['positive']=m
  else:
   X=Xframe(f,'lgbm');objective='regression' if self.method=='lgbm_rmse' else 'tweedie';p=self._lgb_params(objective)
   if objective=='tweedie':p['tweedie_variance_power']=1.3 if self.method=='lgbm_tweedie13' else 1.7
   m=lgb.LGBMRegressor(**p);m.fit(X,z,sample_weight=w,categorical_feature=CAT);self.models['regressor']=m
  self.feature_names=FEATURES;return self
 def predict(self,f,components=False):
  X=Xframe(f,'cat' if self.method.startswith('cat') else 'lgbm')
  comp={}
  if self.method=='hurdle_gamma':
   if self.constant_probability is None:
    c=self.models['classifier'];prob=c.predict_proba(X)[:,1] if hasattr(c,'predict_proba') else c.predict(X)
   else:prob=np.full(len(f),self.constant_probability)
   amount=self.models['positive'].predict(X)*self.scale if 'positive' in self.models else np.zeros(len(f))
   amount=np.maximum(amount,0);p=prob*amount;comp={'arrival_probability':prob,'positive_conditional_mean':amount}
  else:p=self.models['regressor'].predict(X)*self.scale
  p=np.maximum(np.asarray(p,float),0)
  if not np.isfinite(p).all():raise ValueError('Nonfinite predictions')
  return (p,comp) if components else p
