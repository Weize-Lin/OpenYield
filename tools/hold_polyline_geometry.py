"""Independent monotone polyline square geometry, reused from the offline review.

Contacts are enumerated on the saved polylines, not scored by production SNM.
Exactness refers only to these straight segments; no physical/solver error bound.
"""
import math
import time
import numpy as np

def largest_square(lower,upper):
    """Enumerate contact candidates on monotone lower/upper polylines.

    With bottom-left x, side s, a square fits iff lower(x)+s <= upper(x+s).
    On each segment-pair this is a linear inequality. An optimum touches a
    lower knot or its upper contact touches an upper knot (or a flat optimum
    extends to such a boundary). This is independent of rotated-gap scoring.
    """
    lower=np.asarray(lower,float);upper=np.asarray(upper,float)
    for curve in [lower,upper]:
        if not np.isfinite(curve).all() or np.any(np.diff(curve[:,0])<=0) or np.any(np.diff(curve[:,1])>1e-12):
            raise ValueError('Requires finite increasing-x, nonincreasing-y curves; no automatic repair')
    left=max(lower[0,0],upper[0,0]);right=min(lower[-1,0],upper[-1,0])
    if left>=right:raise ValueError('No common lobe domain')
    def trim(curve):
        x=np.r_[left,curve[(curve[:,0]>left)&(curve[:,0]<right),0],right]
        return np.c_[x,np.interp(x,curve[:,0],curve[:,1])]
    lower=trim(lower);upper=trim(upper)
    knots=np.unique(np.r_[lower[:,0],upper[:,0]])
    if np.min(np.interp(knots,upper[:,0],upper[:,1])-np.interp(knots,lower[:,0],lower[:,1])) < -1e-10:
        raise ValueError('Boundaries cross inside lobe')
    # Contacts at each lower knot; invert the upper polyline minus x.
    lx=lower[:,0];ly=lower[:,1];ux=upper[:,0];uy=upper[:,1]
    z=np.interp(ly-lx,(uy-ux)[::-1],ux[::-1])
    x=np.interp(uy-ux,(ly-lx)[::-1],lx[::-1])
    candidates=np.r_[np.c_[lx,z],np.c_[x,ux]]
    feasible=[]
    for a,b in candidates:
        side=b-a
        bottom=float(np.interp(a,lx,ly));top=float(np.interp(b,ux,uy))
        if side>=-1e-12 and bottom+side<=top+2e-12:
            feasible.append(dict(x=float(a),y=bottom,side=float(max(0,side)),top_slack=float(top-bottom-side)))
    if not feasible:raise ValueError('No feasible square candidates')
    result=max(feasible,key=lambda r:r['side'])
    # Independent full-edge inclusion check at every enclosed breakpoint.
    xx=np.unique(np.r_[result['x'],knots[(knots>result['x'])&(knots<result['x']+result['side'])],result['x']+result['side']])
    if np.max(np.interp(xx,lx,ly))>result['y']+2e-12 or np.min(np.interp(xx,ux,uy))<result['y']+result['side']-2e-12:
        raise AssertionError('Square does not fit across the full interval')
    result.update(candidates=len(candidates),edge_inclusion_checked=True)
    return result


def geometry(u,v1,v2):
    u,v1,v2=map(np.asarray,(u,v1,v2))
    if np.any(np.diff(u)<=0):raise ValueError('Nonmonotone sweep')
    d=v1-v2;roots=list(u[d==0])
    for i in np.flatnonzero(d[:-1]*d[1:]<0):roots.append(float(u[i]-d[i]*(u[i+1]-u[i])/(d[i+1]-d[i])))
    roots=sorted(roots)
    unique=[]
    for x in roots:
        if not unique or x-unique[-1]>1e-12:unique.append(x)
    if len(unique)!=3:raise ValueError('Need three genuine crossings; endpoint fallback is forbidden')
    lobes=[]
    for left,right in zip(unique[:-1],unique[1:]):
        uu=np.r_[left,u[(u>left)&(u<right)],right]
        curves=[]
        for vv in [v1,v2]:
            v=np.interp(uu,u,vv);curves.append(np.c_[(uu+v)/math.sqrt(2),(-uu+v)/math.sqrt(2)])
        mid=(max(curves[0][0,0],curves[1][0,0])+min(curves[0][-1,0],curves[1][-1,0]))/2
        if np.interp(mid,curves[0][:,0],curves[0][:,1])<np.interp(mid,curves[1][:,0],curves[1][:,1]):low,high=curves
        else:high,low=curves
        lobes.append(largest_square(low,high))
    return dict(snm_v=min(r['side'] for r in lobes),crossings=unique,lobes=lobes,
                interpretation='Saved monotone polyline geometry only; not continuous-circuit accuracy.')



def geometric_snm(u,v1,v2,vdd):
    """Exact saved-polyline contacts, with numerical and thinning diagnostics."""
    u,v1,v2=[np.asarray(x,float) for x in (u,v1,v2)]
    series=[];thin=[]
    def run(kind,xx,a,b,**meta):
        started=time.perf_counter()
        try:
            result=geometry(xx,a,b)
            entry=dict(kind=kind,points=len(xx),volts=result['snm_v'],status='ok',**meta)
        except (ValueError,AssertionError) as exc:
            result=None;entry=dict(kind=kind,points=len(xx),status='unresolved',reason=str(exc),**meta)
        entry['seconds']=time.perf_counter()-started;series.append(entry)
        return result
    for factor in (4,2):
        for offset in range(factor):
            ix=np.unique(np.r_[0,np.arange(offset,len(u),factor),len(u)-1]).astype(int)
            result=run('thinned_saved_scan',u[ix],v1[ix],v2[ix],factor=factor,offset=offset)
            if result is not None:thin.append(result['snm_v'])
    exact=run('full_saved_polyline',u,v1,v2,factor=1)
    if exact is None:return dict(status='unresolved_polyline',reason=series[-1].get('reason'),levels=series)
    value=exact['snm_v'];subdivisions=[]
    for factor in (2,4):
        xx=np.r_[np.concatenate([u[:-1]+(u[1:]-u[:-1])*k/factor for k in range(factor)]),u[-1]]
        xx=np.sort(xx)
        result=run('collinear_subdivision',xx,np.interp(xx,u,v1),np.interp(xx,u,v2),factor=factor)
        if result is not None:subdivisions.append(result['snm_v'])
    change=max((abs(v-value) for v in subdivisions),default=float('inf'))
    stable=len(subdivisions)==2 and change<=0.0001
    # The interval tests sensitivity to removing saved points. It is not a
    # confidence interval or a bound on the unknown continuous transfer curve.
    values=[value,*thin];eps=64*np.finfo(float).eps*max(1.,abs(float(vdd)),abs(value))
    return dict(status='geometric_diagnostic',method='monotone_polyline_square_contacts',
        volts=value,crossings=exact['crossings'],lobes=exact['lobes'],
        resolution_tolerance_v=eps,numerical_tolerance_v=eps,
        numerical_stability_target_v=0.0001,numerical_stability_change_v=change if math.isfinite(change) else None,
        numerically_stable=stable,levels=series,
        thinning_sensitivity_v=max(abs(v-value) for v in values),
        saved_point_sensitivity_interval_v=[min(values)-eps,max(values)+eps],
        comparison_interval_v=[min(values)-eps,max(values)+eps],
        thinning_complete=len(thin)==6,
        note='Exact contacts on saved monotone polylines; subdivisions do not add circuit information. Thinning is sensitivity only, not Xyce error, continuous-VTC accuracy or a rigorous physical bound.')
