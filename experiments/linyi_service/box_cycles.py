"""C1. Correct the LOOSE movement, retaining every original input and parent source."""
from . import native
from .archive import check


def compile_source():
    original=native.compile_source()
    marker='class Terminal {'
    front,terminal=original.split(marker)
    def change(old,new):
        nonlocal terminal
        check(terminal.count(old)==1,'C1 source context')
        terminal=terminal.replace(old,new)
    change('final int length,width,height,lift;', 'final int length,width,height,lift,cycles;')
    change('times=raw.get("times");','''times=raw.get("times");
            cycles=carrier.equals("LOOSE")?raw.get("pieces").asInt():1;
            require(cycles>=1 && cycles<=3,"invalid box count");
            if(carrier.equals("LOOSE")){
                require(sec("POSITION")==8 && sec("PRESENT")==26 && sec("LOAD")==40+24*cycles,
                        "invalid loose work recipe");
            }''')
    change('void position(){','''int cycle=0;
        void position(){''')
    change('u.bill.collect();','''require(cycle>=0 && cycle<u.cycles,"box sequence");
                if(cycle+1==u.cycles)u.bill.collect();''')
    change('int seconds=u.sec(form?"FORM_LOAD":"LOAD")+3*((mm+999)/1000);',
           '''int base=u.carrier.equals("LOOSE")?40+24:u.sec(form?"FORM_LOAD":"LOAD");
                int seconds=base+3*((mm+999)/1000);''')
    change('index++;\n                    if(index==loads.size())secure();else position();',
           '''if(++cycle==u.cycles){index++;cycle=0;}
                    if(index==loads.size())secure();else position();''')
    return front+marker+terminal


def plan(unit):
    """Return (first, last, supported bottom z, nominal top z) for each actual fork cycle."""
    if unit['carrier']!='LOOSE':
        return [(unit['first'],unit['last'],0,unit['mm'][2])]
    dx,dy,h=unit['articleMm']
    length,width,height=unit['mm']
    n=unit['last']-unit['first']+1
    check(length==dx+40 and width==dy+40 and height==h*n+40 and 1<=n==unit['pieces']<=3
          and unit['grid']==[1,1,n] and unit['times']['LOAD']==40+n*24 and
          unit['times']['POSITION']==8 and unit['times']['PRESENT']==26,'loose package geometry')
    return [(unit['first']+i,unit['first']+i,20+h*i,20+h*(i+1)) for i in range(n)]


def apportion(value,n,first,last):
    check(type(value) is int and value>=n>=1 and 1<=first<=last<=n,'per piece quantity')
    base,rem=divmod(value,n)
    return base*(last-first+1)+max(0,min(last,rem)-first+1)
