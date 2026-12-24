const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const context={window:{},console};vm.createContext(context);vm.runInContext(fs.readFileSync(require('node:path').resolve(__dirname,'../public/workbench-ui.js'),'utf8'),context);
const ui=context.window.OpenYieldUI,plain=x=>JSON.parse(JSON.stringify(x));
test('mean and sample SD use only common saved cost interval, with staircase alignment',()=>{
 const curves=[[{cost:2,pfail:.1},{cost:6,pfail:.2},{cost:10,pfail:.4}],[{cost:3,pfail:.3},{cost:8,pfail:.5}]];
 const a=plain(ui.aggregate(curves));assert.deepEqual(a.map(x=>x.cost),[3,6,8]);assert.equal(a[0].pfail,.2);assert.ok(Math.abs(a[0].sd-Math.sqrt(.02))<1e-12);assert.equal(a[2].pfail,.35);
});
test('missing planned seed curve cannot silently become an available-seed mean',()=>{
 assert.deepEqual(plain(ui.aggregate([[{cost:1,pfail:.2}],[]])),[]);
 const a=ui.series([{estimator:'mc',seed:1,status:'complete',convergence:{status:'saved',points:[{cost:1,pfail:.2}]}},{estimator:'mc',seed:2,status:'failed'}],'mean',1)[0];
 assert.equal(a.points.length,0);assert.deepEqual(plain(a.missing),[2]);assert.equal(a.partial,true);
});
test('single seed keeps zero, above-one and actual estimates unchanged',()=>{
 const a=ui.series([{estimator:'mnis',seed:3,status:'complete',convergence:{status:'saved',points:[{cost:1,pfail:0},{cost:2,pfail:2.1}]}}],'single',3)[0];
 assert.deepEqual(plain(a.points),[{cost:1,pfail:0},{cost:2,pfail:2.1}]);
});
test('one-seed SD remains unknown',()=>assert.equal(ui.aggregate([[{cost:1,pfail:.3}]])[0].sd,null));
test('catalog initializes and replaces browser defaults, including zero and fractional values',()=>{
 const defaults={ais:{gaussian_std_scale:.5},acs:{gaussian_per_round:512,target_per_round:128},
   hscs:{radii:Array.from({length:15},(_,i)=>1+.5*i)},mc:{batch_size:64},efial:{max_anchor_history:0}};
 ui.configureAlgorithms(Object.entries(defaults).map(([id,defaults])=>({id,defaults})));
 assert.deepEqual(plain(ui.defaults),defaults);
 ui.configureAlgorithms([{id:'mc',defaults:{batch_size:17}}]);
 assert.deepEqual(plain(ui.defaults),{mc:{batch_size:17}});
 ui.configureAlgorithms(Object.entries(defaults).map(([id,defaults])=>({id,defaults})));
 assert.equal(ui.defaults.ais.gaussian_std_scale,.5);assert.equal(ui.defaults.acs.gaussian_per_round,512);assert.equal(ui.defaults.acs.target_per_round,128);assert.equal(ui.defaults.hscs.radii.length,15);assert.equal(ui.defaults.mc.batch_size,64);
});

test('large saved curves use binary staircase lookup and avoid argument spread limits',()=>{
 const c=Array.from({length:5000},(_,i)=>({cost:i+1,pfail:i/5000}));
 const all=ui.aggregate(Array.from({length:20},()=>c));assert.equal(all.length,5000);assert.ok(Math.abs(all.at(-1).pfail-c.at(-1).pfail)<1e-12);
 assert.deepEqual(plain(ui.extent(Array.from({length:200000},(_,i)=>i),0,1)),[0,199999]);
});
