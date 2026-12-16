"""Q1 mechanical correction and fixed waiting-policy calibration. All arms retained."""
import sys
from . import inputs,native,review
from .archive import HERE,DESIGN,Run,check,dump,read,parent

CORRECT=["queue.py","queue_note.md","Queue.java.txt"]
DIAGNOSTIC="RUN_20261215_164356_review"

def source():
    raw=native.source()
    repairs=[
        ('void enqueue(int i){plan(i).jobs[at[i]].waiters.add(i);}',
         (HERE/"Queue.java.txt").read_text(encoding="utf8").replace("fairEnqueue","enqueue")),
        ('must(station%window==0', 'initQueues();must(station%window==0'),
        ('for(var q:queues.values())while(!q.isEmpty() && start(q.element()))q.remove();','admit();'),
        ('>=param("age")','>=policy.get("age").asInt()')]
    for a,b in repairs:
        check(raw.count(a)==1,"Q1 source context")
        raw=raw.replace(a,b)
    return raw

def window(origin,d):
    data=inputs.window(origin,d)
    known={a["id"]:a for a in data["scenarios"]}
    cases=[("ORIG","原配置 · 外购","BASE",24),("ALL","定容 · 外购","BUY",24),
           ("H24","混合 · 保留两轮","MIX",24),("H12","混合 · 保留一轮","MIX",12),
           ("H00","混合 · 首轮回退","MIX",0)]
    arms=[dict(known[key],id=code,name=title,age=3600*hours) for code,title,key,hours in cases if key in known]
    return dict(data,scenarios=arms)

def run(ident,d):
    with Run("queue",f"queue {ident} {d}",native.DEPS+CORRECT,inputs=ident,days=d) as r:
        _,v,_=r.source(ident,"inputs",["model.json"])
        r.source(DIAGNOSTIC,"review",["summary.json"])
        data=window(read(v/"model.json"),d)
        native.execute(r,data,dict(inputs=ident,days=d,correction="Q1"),source())
    native.close_session(parent(r.out.name,"queue",True)[1])

def check_arms(ident,profiles,evidence,*names):
    cmd="queue audit "+" ".join([ident,profiles,evidence,*names])
    with Run("recheck",cmd,review.DEPS+native.DEPS+CORRECT,inputs=ident,profiles=profiles,
             evidence=evidence,windows=names) as r:
        base=review.common(r,ident,profiles,evidence)
        cases={}
        for d,name in zip(DESIGN["days"],names,strict=True):
            meta,res,ticks=review.pull(r,name,"queue")
            check(meta["inputs"]==ident and meta["days"]==d and meta["correction"]=="Q1","Q1 comparison")
            cases.update(review.evaluate(r,window(base[0],d),meta,res,ticks,base,name))
        dump(r.out/"summary.json",dict(cases=cases,stage="QUEUE_CALIBRATION",allOrders=True))
        r.note("All corrected clocks, loading and accounts verified")

if __name__=="__main__":
    if sys.argv[1]=="audit":
        check_arms(*sys.argv[2:])
    else:
        run(sys.argv[1],int(sys.argv[2]))
