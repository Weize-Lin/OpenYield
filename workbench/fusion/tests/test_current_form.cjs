const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../public/app.js'), 'utf8');
const part = source.slice(source.indexOf('  function assertConfig(config) {'), source.indexOf('  function number(id) {'));
class Element {
  constructor() { this.value=''; this.children=[]; this.events={}; }
  replaceChildren(...children) { this.children=children; }
  append(...children) { this.children.push(...children); }
  setAttribute() {}
  addEventListener(name, fn) { this.events[name]=fn; }
}
const elements={}; const $=id => elements[id] ||= new Element();
const config={experiment:{case:'sram_6t_hold_snm',corner:'TT',vdd:1,temperature_c:27,
  relative_std:.05,threshold_mv:327.65,batch_size:64,circuit:{array:[1,1,false],target:[0,0],variation_mode:'custom'}},
  budget_per_algorithm:10000,max_algorithm_draws:10000,seeds:[11],
  estimators:[{id:'mnis-a',algorithm:'mnis',configuration_name:'原配置名',parameters:{center_blend:.3}},
    {id:'mnis-b',algorithm:'mnis',configuration_name:'另一配置',parameters:{center_blend:.4}}]};
$('json').value=JSON.stringify(config);
const errors=[];const context={console,JSON,Number,Set,$,state:{touched:new Set()},names:['mc','mnis','ais','acs','hscs'],
  restrictions(){},node:()=>new Element(),document:{createElement:()=>new Element()},
  invalidate(){},feedback:error=>errors.push(error),errorText:e=>e.message};
let changeProfile;
context.window={OpenYieldUI:{parameters(container,config,change){changeProfile=change;},preview(){}}};
vm.createContext(context);vm.runInContext(part+'\nfill(JSON.parse($("json").value));',context);
changeProfile('mnis-a','configuration_name','新的中文配置名');
const actual=JSON.parse($('json').value);
assert.equal(actual.estimators[0].configuration_name,'新的中文配置名');
assert.deepEqual(actual.estimators[0].parameters,{center_blend:.3});
assert.deepEqual(actual.estimators[1],config.estimators[1]);
assert.equal(errors.length,0);
actual.estimators[0].mode='paper';actual.estimators[0].paper_settings={center_blend:.3};
$('json').value=JSON.stringify(actual);changeProfile('mnis-a','center_blend',.6);
const changed=JSON.parse($('json').value);
assert.equal(changed.estimators[0].parameters.center_blend,.6);
assert.equal(changed.estimators[0].mode,undefined);
assert.equal(changed.estimators[0].paper_settings,undefined);
assert.deepEqual(changed.estimators[1],config.estimators[1]);
const from=source.indexOf('  function methodDescription(method) {');
const to=source.indexOf('  function noScore(',from);
const summaryContext={finite:Number.isFinite,text:String,percent:x=>`${100*x}%`,labelStatus:x=>x};
vm.createContext(summaryContext);vm.runInContext(source.slice(from,to),summaryContext);
const description=vm.runInContext('methodDescription({strategy:{estimator_profile:{algorithm:"mnis",configuration_name:"配置A",parameters:{pilot_fraction:.4,center_blend:.3,target_fraction:.2}}}})',summaryContext);
assert.ok(description.includes('40%'));assert.ok(description.includes('30%'));assert.ok(description.includes('20%'));
console.log('Current form passed: Chinese name, two independent profiles, preserved parameters, resolved sampling summary.');
