"""Physical certificates per public file. No schedule or arrival information.

A signature counts required disjoint floor columns, grouped by rotatable
footprint, after pooling boxes within each kind only. It ignores who owns
which box. Do not reuse this index for overhangs, multiple orientations
involving height, heterogeneous stacking, or cross-file forecasts.
"""
from collections import Counter, defaultdict

from experiments.linyi_public_fifo.verify import check_layout
from experiments.linyi_public_fifo.inputs import require
from experiments.linyi_joint_check.policy import Ticket
from .geometry import Geometry


class Library:
    def __init__(self,case):
        self.case=case
        self.geo=Geometry(case)
        self.jobs={i:Ticket(i,0,d,*case.ledger[i]) for i,d in case.customers.items()}
        self.kind_order=tuple(sorted(case.kinds))
        self.rect={k:tuple(sorted(t[:2])) for k,t in case.kinds.items()}
        self.layers={k:2 if t.height*2<=case.vehicle.height and
                     t.length*t.width*t.bearing7>=t.mass100*100000 else 1
                     for k,t in case.kinds.items()}
        self.names=tuple(sorted(set(self.rect.values())))
        self.mapping={k:self.names.index(self.rect[k]) for k in self.kind_order}
        self.order_counts={i:tuple(d.items()) for i,d in case.customers.items()}
        self.profile={}
        self.fits={}
        self.positive={}
        self.negative={}
        self.queries={}
        self._views={}
        self._statuses={}
        self._possible=False

    def signature(self,g):
        if g in self.profile:
            return self.profile[g]
        require(g and g==tuple(sorted(set(g))),"noncanonical group")
        pooled={}
        for i in g:
            for kind,n in self.order_counts[i]:
                pooled[kind]=pooled.get(kind,0)+n
        numbers=[0]*len(self.names)
        for k,n in pooled.items():
            numbers[self.mapping[k]]+=(n+self.layers[k]-1)//self.layers[k]
        self.profile[g]=result=tuple(numbers)
        return result

    def necessary(self,g):
        if g not in self.fits:
            self.fits[g]=(self.geo.lower(g)==1)
        return self.fits[g]

    def add(self,group,result,source):
        g=tuple(group)
        key=self.signature(g)
        state=result["verdict"]
        old=self.queries.get(g)
        if old is not None:
            require(old[0]==state,"inconsistent repeated verdict")
            return
        self.queries[g]=(state,source,result["reason"])
        if state=="PLACED":
            require(self.necessary(g) and result["reason"]=="PLACED","physical contradiction")
            layout=result["layout"]
            check_layout(self.case,g,layout)
            floor=Counter(tuple(sorted(p[6:8])) for p in layout if p[5]==0)
            require(all(a<=floor[shape] for a,shape in zip(key,self.names)),"too few stored columns")
            self.positive.setdefault(key,(g,source,layout))
        elif state=="INFEASIBLE":
            if result["reason"]=="NO_PACKING":
                require(result["method"]=="CP_SAT","no complete proof")
                self.negative.setdefault(key,(g,source))
            else:
                require(not self.necessary(g), "unconfirmed simple conflict")
        else:
            require(state=="UNRESOLVED" and result["reason"]=="UNRESOLVED","unexpected status")
        self._possible=False

    def index(self):
        """For each multiset coordinate build bitsets of all supersets and subsets."""
        def init(table):
            full=(1<<len(table))-1
            coords=[]
            for d in range(len(self.names)):
                m=max((x[d] for x in table),default=0)
                bits=[0]*(m+1)
                for i,x in enumerate(table):
                    bits[x[d]]|=1<<i
                # up[t] = source count >= t, down[t] = source count <= t
                up=[0]*(m+2)
                down=[0]*(m+1)
                for i,b in enumerate(bits):
                    down[i]=(down[i-1] if i else 0)|b
                    up[i+1]=full ^ down[i]
                up[0]=full
                coords.append((m,up,down))
            return full,coords,tuple(table.values())
        self._p=init(self.positive)
        self._n=init(self.negative)
        self._views={}
        self._statuses={}
        self._possible=True
        for sig in self.positive:
            require(self.provider(sig)[0]==1,"known geometry contradicted")

    def provider(self,key):
        if not self._possible:
            self.index()
        if key in self._views:
            return self._views[key]
        positive,P,yes=self._p
        negative,N,no=self._n
        for n,p,q in zip(key,P,N):
            if n and positive:
                positive&=p[1][n] if n<=p[0] else 0
            if negative and n<q[0]:
                negative&=q[2][n]
            if not (positive or negative):
                break
        require(not (positive and negative),"conflicting geometric evidence")
        if positive:
            result=(1,yes[(positive&-positive).bit_length()-1])
        elif negative:
            result=(-1,no[(negative&-negative).bit_length()-1])
        else:
            result=(0,None)
        self._views[key]=result
        return result

    def classify(self,g):
        if not self._possible:
            self.index()
        if g not in self._statuses:
            self._statuses[g]=self.provider(self.signature(g))[0] if self.necessary(g) else -1
        return self._statuses[g]

    def unknown(self,g):
        return self.classify(g)==0 and g in self.queries

    def proof(self,g):
        """Make new ticket-level coordinates from an existing larger floor layout."""
        require(self.classify(g)==1,"missing physical certificate")
        origin,source,layout=self.provider(self.signature(g))[1]
        cells=defaultdict(list)
        for x in layout:
            if x[5]==0:
                cells[tuple(sorted(x[6:8]))].append(x)
        result=[]
        for k in self.kind_order:
            t=self.case.kinds[k]
            boxes=[(i,k,z+1) for i in g for z in range(self.case.customers[i].get(k,0))]
            L=self.layers[k]
            for start in range(0,len(boxes),L):
                p=cells[self.rect[k]].pop()
                for layer,ref in enumerate(boxes[start:start+L]):
                    result.append([*ref,p[3],p[4],layer*t.height,p[6],p[7],t.height])
        check_layout(self.case,g,result)
        return dict(parent=list(origin),source=source,layout=result)

    def catalogue(self):
        return dict(direct=len(self.queries),positive_shapes=len(self.positive),
                    negative_shapes=len(self.negative),unresolved=sum(r[0]=="UNRESOLVED" for r in self.queries.values()))
