import math,unittest
import numpy as np
from scipy.optimize import linprog
from hold_polyline_geometry import largest_square,geometry,geometric_snm

class PolylineTests(unittest.TestCase):
    def test_rectangle(self):
        self.assertAlmostEqual(largest_square([[0,0],[.4,0]],[[0,.3],[.4,.3]])['side'],.3)
    def test_sloping_corridor(self):
        self.assertAlmostEqual(largest_square([[0,.2],[1,-.3]],[[0,1],[1,.5]])['side'],.8/1.5)
    def test_asymmetric_knots(self):
        r=largest_square([[0,0],[.12,-.03],[1,-.25]],[[0,.6],[.7,.425],[1,.35]])
        self.assertAlmostEqual(r['side'],.6/1.25);self.assertTrue(r['edge_inclusion_checked'])
    def test_segment_pair_independent_linear_program(self):
        low=np.array([[0,.3],[.2,.26],[.6,.1],[1,0]])
        high=np.array([[0,1],[.4,.9],[.8,.45],[1,.4]])
        answer=0.
        for i in range(len(low)-1):
            for j in range(len(high)-1):
                ml=(low[i+1,1]-low[i,1])/(low[i+1,0]-low[i,0]);cl=low[i,1]-ml*low[i,0]
                mh=(high[j+1,1]-high[j,1])/(high[j+1,0]-high[j,0]);ch=high[j,1]-mh*high[j,0]
                r=linprog([1,-1],A_ub=[[ml-1,1-mh],[1,-1]],b_ub=[ch-cl,0],bounds=[(low[i,0],low[i+1,0]),(high[j,0],high[j+1,0])],method='highs')
                if r.success:answer=max(answer,-r.fun)
        self.assertAlmostEqual(largest_square(low,high)['side'],answer,places=12)
    def test_known_two_lobes_and_stability(self):
        u=np.array([-.5,-.25,0,.25,.5]);d=np.array([0,.3,0,-.3,0]);a=.5+d/2;b=.5-d/2
        self.assertAlmostEqual(geometry(u,a,b)['snm_v'],.3/math.sqrt(2),places=12)
        # Dense collinear saved data keeps both lobes in every predeclared thinning.
        xx=np.linspace(-.5,.5,101);r=geometric_snm(xx,np.interp(xx,u,a),np.interp(xx,u,b),1)
        self.assertTrue(r['numerically_stable']);self.assertLess(r['numerical_stability_change_v'],1e-12)
    def test_nonmonotone_not_repaired(self):
        with self.assertRaises(ValueError):largest_square([[0,0],[1,.1]],[[0,1],[1,.8]])
    def test_single_crossing_not_padded(self):
        with self.assertRaisesRegex(ValueError,'three genuine'):geometry(np.array([-1.,0,1]),np.array([-1.,0,1]),np.zeros(3))

if __name__=='__main__':unittest.main(verbosity=2)
