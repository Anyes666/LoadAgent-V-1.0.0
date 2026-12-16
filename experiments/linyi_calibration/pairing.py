"""Same invoices, fixed dispatch. Check exact sampled pairs and a sufficient dominance inequality."""
from collections import Counter
from fractions import Fraction
from .archive import Run, check, read, dump

def quantity(vector,method):
    v,g,n=vector
    check(n==1 and g>0 and v>0,"quantity")
    m=Fraction(g,10**6)
    c=Fraction(v,10**9)
    return {"billable":max(m,5*c/16),"tonne":m,"m3":c}[method]

def envelope(A,B,revenue,fixed_a,fixed_b):
    """If B has positive listed contribution, which lower bound holds for profit(A)-profit(B)?
    A and B count identical invoices together, so shared rounding errors cancel exactly.
    """
    check(all(q>0 and n>0 for c in (A,B) for q,n in c.items()),"positive quantities")
    qa=sum(A.elements(),Fraction(0))
    qb=sum(B.elements(),Fraction(0))
    check(qb>0,"B needs purchased service")
    n=B.total()
    different=(B-A).total()+(A-B).total()
    def pair(x):
        return [x.numerator,x.denominator]
    # With invoice rounding error bounded by .5 fen, a positive *integer* B leaves >= 1 fen.
    upper=(Fraction(revenue-fixed_b-1)+Fraction(n,2))/qb
    lower=fixed_b-fixed_a+min(0,(qb-qa)*max(0,upper))-Fraction(different,2)
    small=-((-lower.numerator)//lower.denominator)
    return dict(exposureA=pair(qa),exposureB=pair(qb),uncancelled=different,
          costDifference=fixed_b-fixed_a,limitRateFen=pair(upper),lowerFen=small,
          certified=upper>=0 and revenue>fixed_b and small>0,positivePossibleAtZero=revenue>fixed_b)

def paired(A,B,key):
    def index(entry):
        return {(r["group"],r["position"],r["mechanism"],r["level"]):r for r in entry["account"]["prices"]
                if r["position"]==key}
    aa,bb=map(index,(A,B))
    check(aa.keys()==bb.keys() and all(aa[k]["rate"]==bb[k]["rate"] for k in aa),"unmatched rates")
    ret={}
    for kind in ("directBalanceFen","rosterBalanceFen"):
        vals=[(aa[k][kind],bb[k][kind]) for k in aa]
        ret[kind]=dict(n=len(vals),aPositive=sum(a>0 for a,b in vals),bPositive=sum(b>0 for a,b in vals),
            bLarger=sum(b>a for a,b in vals),bPositiveAndLarger=sum(b>max(0,a) for a,b in vals),
            bPositiveAndEqual=sum(b==a and a>0 for a,b in vals))
    return ret

def compare(a,b,books_a,books_b):
    revenue=a["account"]["totals"]["net"]
    check(revenue==b["account"]["totals"]["net"],"different earning base")
    fixed={}
    for k in ("netDirectFen","netRosterFen","netFullRosterFen"):
        fixed[k]=[revenue-z["account"]["finances"][k]-z["account"]["finances"]["purchaseFen"] for z in (a,b)]
    proof={method:{} for method in ("billable","tonne","m3")}
    for method,table in proof.items():
        qa,qb=[Counter(quantity(k,method) for k in rows) for rows in (books_a,books_b)]
        for key,(x,y) in fixed.items():
            table[key]=envelope(qa,qb,revenue,x,y)
    return dict(a=a["id"],b=b["id"],fixed=fixed,proof=proof,
                sampled={k:paired(a,b,k) for k in ("purchase","carrier_requirement")})

def run(valid,scenario):
    with Run("pairing",f"pairing {valid} {scenario}",["pairing.py","billing.py"],
             basis=valid,scenario=scenario) as r:
        a,v,m=r.source(valid,"validation",["summary.json"])
        _,k,_=r.source(scenario,"lots",["model.json"])
        check(m["data_hash"][scenario]==r.m["data_hash"][scenario],"model identity")
        rows=read(a/"summary.json")["cases"]
        model=read(k/"model.json")
        plans={x["id"]:x["plans"] for x in model["scenarios"]}
        def focus(key):
            case=rows[key]
            path=key+".json"
            info=read(r.pin(path,v/path,m["private_hashes"][path]))
            known=plans[case["id"]]
            items=[tuple(known[model["stream"][u["i"]][1]]["book"]) for u in info["ledger"] if u["trip"]<0]
            check(len(items)==case["bought"],"completeness")
            counts=Counter(items)
            for record in case["account"]["prices"]:
                rate=record["rate"]
                counted=0
                for book,multiplicity in counts.items():
                    value=quantity(book,record["mechanism"])
                    f=value.numerator*rate[0];g=value.denominator*rate[1]
                    counted+=multiplicity*((2*f+g)//(2*g))
                check(counted==record["totalFen"],"invoice cent audit")
            release=[leg["complete"]-trip["exit"] for trip in info["trips"] for leg in trip["legs"][-1:]]
            last=[(t["legs"][-1]["complete"]-t["token_free_s"]) for t in info["trips"]]
            return case,items,dict(trips=len(release),pastToken=sum(t>0 for t in last),
                maxServiceRemainingS=max(last,default=None),lastStopDeliveryS=release,
                maxSimulatedEnd=max(u["proxy"] for u in info["ledger"]))
        r.note("Independently round the price matrix and compare paired results")
        diag,proof={},{}
        for n in (1,7,14,30):
            a,aa,diag[f"{n}_OUT"]=focus(f"{n}_OUT")
            b,bb,diag[f"{n}_SQ"]=focus(f"{n}_SQ")
            c,cc,diag[f"{n}_RECT"]=focus(f"{n}_RECT")
            proof[str(n)]=dict(purchase=compare(a,b,aa,bb),shape=compare(c,b,cc,bb))
            if n==1:
                e,ee,diag["1_ONE"]=focus("1_ONE")
                proof["1"]["points"]=compare(e,b,ee,bb)
        dump(r.out/"proof.json",dict(timing=diag,windows=proof))
        r.note("No new tariffs quoted or optimized")

if __name__=="__main__":
    import sys
    run(*sys.argv[1:])
