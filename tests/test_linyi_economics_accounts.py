"""Tiny, constructed examples only."""
from itertools import combinations
from unittest import TestCase
from experiments.linyi_economics import atoms, sourcebook, bridge, alternate, focus, audit_lots, exports


class TicketFacts(TestCase):
    def data(self):
        return (dict(weightG=500_000,declaredMm3=1_000_000_000,pieces=1,physicalAuthority=False,
                     actualIdentity=None,actualDeclaration=None,actualRestraint=None,netFreightFen=80,freightFen=100),
                {"合计运费":100,"净运费":80,"结算干线费":60,"单票毛利":None,
                 "现返":0,"欠返":20,"送货费":0,"结算外转费":None})

    def entry(self,p,f):
        return sourcebook.entry(p,{"eligible":True},f,[10,1])

    def test_missing_and_explicit_zero_are_distinct(self):
        p,f=self.data()
        row=self.entry(p,f)
        self.assertEqual((row["externalBlank"],row["externalZero"],row["missingMargin"]),(1,0,1))
        f["结算外转费"]=0
        result=sourcebook.aggregate([row,self.entry(p,f)])
        self.assertEqual((result["externalBlank"],result["externalZero"],result["unknown"]),(1,1,2))
        self.assertEqual(result["confirmed"],0)

    def test_overlap_bounded_by_both_terms(self):
        p,f=self.data()
        for value,expected in ((4,4),(17,5)):
            f["结算外转费"]=value
            f["欠返"]=20-value
            row=self.entry(p,f)
            self.assertEqual(row["overlap"],expected)
            self.assertEqual(row["net"],80)

    def test_zeroing_a_deduction_or_granting_rights_is_not_silent(self):
        p,f=self.data()
        f["欠返"]=0
        with self.assertRaises(ValueError):
            self.entry(p,f)
        p,f=self.data()
        p["actualIdentity"]="verified"
        with self.assertRaises(ValueError):
            self.entry(p,f)

    def test_identical_label_different_gate(self):
        p=dict(channel="STANDARD",solo=True,kind="FRAME",reason="PHYSICAL_EVIDENCE_REQUIRED")
        self.assertEqual(atoms.stage(dict(p,requiresDeclaration=True),dict(eligible=False)),"PHYSICAL")
        self.assertEqual(atoms.stage(dict(p,requiresDeclaration=False),dict(eligible=True)),"STRICT")
        with self.assertRaises(ValueError):
            atoms.stage(dict(channel="ISO"),dict(eligible=True))

    def test_ticket_rounding_does_not_commute_with_adding_weight(self):
        a=atoms.buy(1,500000,[1,1])
        self.assertEqual(a,1)
        self.assertGreater(a+a,atoms.buy(2,1000000,[1,1]))
        self.assertEqual(atoms.buy(3200000000,1,[17,1]),17)
        with self.assertRaises(ValueError):
            atoms.buy(0,5000,[1,1])

    def test_tariff_dimensions_and_non_additive_effect(self):
        self.assertEqual(atoms.buy(320000000,1000000,[100,1])+atoms.buy(3200000000,100000,[100,1]),200)
        self.assertEqual(atoms.buy(3520000000,1100000,[100,1]),110)
        self.assertEqual(atoms.split2(10,11,10,14),(5,3))
        self.assertEqual(atoms.split2(10,10,11,14),(3,5))
        self.assertEqual(atoms.split2(100,70,150,120),(-60,100))

    def test_paid_floor(self):
        self.assertEqual(bridge.floor_fee(13000,455),0)
        self.assertEqual(bridge.floor_fee(12999,455),1)
        self.assertEqual(bridge.floor_fee(12999,455,0),0)
        self.assertEqual(bridge.floor_fee(100,10,0),10)
        with self.assertRaises(ValueError):
            bridge.floor_fee(2000,0)


class Intervals(TestCase):
    def test_prefix_and_direct_cap_agree_at_ties(self):
        points=[(1,(2400,140,300),(2000,1200,1700,3200)),(1,(800,210,246),(100,90,-60,190)),
                (170541,(1600,150,180),(1000,900,720,1900)),(170542,(1000,170,104),(800,600,350,1400))]
        pricing=[(0,0,0),(2_000_000,0,0),(0,60_000_000,0),(0,0,31_000_000)]
        lim=(2500,459,402)
        snapshots=alternate.series(points,pricing,[lim])[0]
        self.assertEqual(len(snapshots),3)
        for values,rows in zip(snapshots,(points[:3],points[2:],points[3:]),strict=True):
            self.assertEqual(focus.cap_group(rows,pricing,lim),values)
            for size in range(len(rows)+1):
                for subset in combinations(rows,size):
                    if all(sum(x[1][i] for x in subset)<=lim[i] for i in range(3)):
                        for i in range(4):
                            self.assertLessEqual(sum(x[2][i] for x in subset),values[i])

    def test_aggregate_must_pass_both_gates_and_one_cent(self):
        a,b,c=301000,2597,3427
        self.assertEqual(alternate.window([a,b,c,a+b],1000)[:4],(True,False,False,False))
        self.assertEqual(alternate.window([a,b+1,c,a+b],1000)[2],False)
        self.assertEqual(alternate.window([a,b+1,c,a+b+1],1000)[3:],(True,False,0))
        self.assertTrue(alternate.window([a,b+1,c+300000,a+b+1],1000)[4])

    def test_mass_inversion_is_rejected(self):
        u=dict(tareG=0,netG=90,mm=[20,20,20])
        with self.assertRaises(ValueError):
            alternate.values(dict(units=[u],weightG=100),{},0)

    def test_fixed_geometry_checks_end_and_loaded_footprint(self):
        truck=dict(mm=[1100,1200,2000],door_mm=[1100,1800])
        z=dict(mm=[800,1000,600],grid=[1,1,1],articleMm=[760,960,550],liftMm=85,first=1,last=1,
               pieces=1,tareG=1000,grossG=11000,times={"POSITION":8,"PRESENT":26,"LOAD":64})
        p=dict(pieces=1,weightG=10000,units=[z])
        self.assertEqual(audit_lots.positions([p],truck),(11000,480000000,800,98,True))
        self.assertFalse(audit_lots.positions([p],dict(truck,mm=[1099,1200,2000]))[-1])
        self.assertFalse(audit_lots.positions([p],dict(truck,door_mm=[1099,1800]))[-1])
        self.assertFalse(audit_lots.positions([p],dict(truck,door_mm=[1100,684]))[-1])
        z["first"]=2
        with self.assertRaises(ValueError):
            audit_lots.positions([p],truck)

    def test_empty_or_partial_invoice(self):
        rows=[{"price":1500,"work":100},{"price":1500,"work":100}]
        self.assertEqual(audit_lots.charge(rows,[]),0)
        self.assertEqual(audit_lots.charge(rows,[0]),12290)
        self.assertEqual(audit_lots.charge(rows,[0,1]),12490)

    def test_csv_encodes_half_cent_and_missing(self):
        self.assertEqual(exports.num(797303,200,3),"3986.515")
        self.assertEqual(exports.num(None),"")
        self.assertEqual(exports.encoded([["字段","次项"],["A",0]]).decode("utf-8-sig"),"字段,次项\r\nA,0\r\n")
