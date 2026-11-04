import copy,datetime as dt,importlib.util,json,tempfile,unittest,os,subprocess,shutil
from pathlib import Path
P=os.environ.get('HL7_JIRA_SCRIPT')
if not P:
 candidates=[Path(__file__).resolve().parent/'jira_votes.py',Path(__file__).resolve().parents[1]/'scripts'/'jira_votes.py',Path.cwd()/'scripts'/'jira_votes.py']
 P=str(next(path for path in candidates if path.exists()))
spec=importlib.util.spec_from_file_location('jira_votes',P);j=importlib.util.module_from_spec(spec);spec.loader.exec_module(j)
CFG={'host':'localhost:9222','jira_tab':'synthetic-jira','confluence_tab':'synthetic-notes','page_id':'synthetic-page','draft_id':None,'meeting_date':'2030-01-15','jira_origin':'https://jira.example.test'}
V,D,R,I,C='customfield_70001','customfield_70002','customfield_70003','customfield_70004','customfield_70005'

def fixture(negative=False):
 issue={'key':'TEST-42','names':{V:'Resolution Vote',D:'Vote Date',R:'Resolution Description',I:'Change Impact',C:'Change Category'},'fields':{'summary':'Synthetic test issue','updated':'2030-01-15T10:00:00Z','status':{'id':'open','name':'Triaged','statusCategory':{'key':'indeterminate'}},'resolution':{'id':'negative' if negative else 'positive','name':'Not Persuasive' if negative else 'Persuasive'},V:None,D:None,R:'Exact user text.\r\nSHOULD remain untouched.',I:None,C:None,'reporter':{'name':'synthetic-user','displayName':'Synthetic User'},'customfield_70006':['synthetic-spec']}}
 transition={'id':'reject' if negative else 'approve','name':'Reject Request' if negative else 'Will Update Spec','to':{'id':'no-change' if negative else 'change-required','name':'Resolved - No Change' if negative else 'Resolved - change required','statusCategory':{'key':'done'}},'fields':{V:{'name':'Resolution Vote','required':False,'schema':{'type':'string'}},D:{'name':'Vote Date','required':False,'schema':{'type':'date'}},R:{'name':'Resolution Description','required':False,'schema':{'type':'string'}},I:{'name':'Change Impact','required':False,'schema':{'type':'option'}},C:{'name':'Change Category','required':False,'schema':{'type':'option'}}}}
 if not negative:transition['fields']['resolution']={'name':'Resolution','required':True,'schema':{'type':'resolution'},'allowedValues':[{'id':'positive','name':'Persuasive'}]}
 source={'state':'fresh','observed_at':j.utcnow().isoformat(),'page_id':'synthetic-page','source':'editor','title':'Synthetic meeting 2030-01-15','meeting_date':'2030-01-15','url':'https://confluence.example.test/page','votes':[{'issue':'TEST-42','mover':'Alex Example','seconder':'Taylor Sample','for':7,'against':0,'abstain':1,'vote':'Alex Example / Taylor Sample: 7-0-1'}],'conflicts':[],'errors':[]}
 return issue,[transition],source

class FakeJira:
 def __init__(self,issue,transitions,mode='success'):self.issue=copy.deepcopy(issue);self.transitions=copy.deepcopy(transitions);self.mode=mode;self.writes=0;self.reads=0
 def get_issue(self,key):self.reads+=1;return copy.deepcopy(self.issue)
 def get_transitions(self,key):return copy.deepcopy(self.transitions)
 def guarded_transition(self,plan,payload):
  self.writes+=1
  if self.mode=='uncertain-before':raise TimeoutError('Synthetic timeout')
  for k,v in payload['fields'].items():
   if isinstance(v,dict) and 'id' in v:self.issue['fields'][k]['id']=v['id']
   elif isinstance(v,dict) and 'name' in v:self.issue['fields'][k]['name']=v['name']
   else:self.issue['fields'][k]=copy.deepcopy(v)
  t=next(x for x in self.transitions if x['id']==payload['transition']['id']);self.issue['fields']['status']=copy.deepcopy(t['to']);self.issue['fields']['updated']='2030-01-15T10:01:00Z'
  if self.mode=='uncertain-after':raise TimeoutError('Synthetic timeout after commit')
  return {'status':204,'body':''}

class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'plan.json';self.issue,self.transitions,self.source=fixture();self.plan=j.build_plan(CFG,'TEST-42',self.issue,self.transitions,self.source);self.fake=FakeJira(self.issue,self.transitions)
 def apply(self,plan=None,source=None,fake=None):
  plan=plan or self.plan
  return j.apply_plan(plan,j.digest(plan),self.path,fake or self.fake,lambda _:copy.deepcopy(source or self.source))
 def test_dynamic_fields_and_minimal_payload(self):
  self.assertEqual(set(self.plan['payload']['fields']),{V,D,'resolution'});self.assertEqual(self.plan['before_fields'][R],self.issue['fields'][R])
 def test_success_and_idempotent_repeat(self):
  result=self.apply();self.assertTrue(result['protected_fields_unchanged']);self.assertTrue((Path(result['audit'])/'after.json').exists());self.assertEqual(self.fake.issue['fields'][R],self.issue['fields'][R]);self.assertEqual(self.apply()['state'],'already_recorded');self.assertEqual(self.fake.writes,1)
 def test_fresh_vote_change_rejected(self):
  source=copy.deepcopy(self.source);source['votes'][0]['for']=8;source['votes'][0]['vote']='Alex Example / Taylor Sample : 8-0-1'
  with self.assertRaises(j.GuardError):self.apply(source=source)
  self.assertEqual(self.fake.writes,0)
 def test_meeting_date_change_rejected(self):
  source=copy.deepcopy(self.source);source['meeting_date']='2030-01-16'
  with self.assertRaises(j.NeedInput):self.apply(source=source)
 def test_stale_source_rejected(self):
  source=copy.deepcopy(self.source);source['observed_at']=(j.utcnow()-dt.timedelta(seconds=61)).isoformat()
  with self.assertRaises(j.GuardError):self.apply(source=source)
 def test_error_state_rejected(self):
  source=copy.deepcopy(self.source);source['state']='stale'
  with self.assertRaises(j.GuardError):self.apply(source=source)
 def test_concurrent_text_change_rejected_even_without_updated_change(self):
  self.fake.issue['fields'][R]+=' Edited concurrently.'
  with self.assertRaises(j.GuardError):self.apply()
  self.assertEqual(self.fake.writes,0)
 def test_concurrent_updated_change_rejected(self):
  self.fake.issue['fields']['updated']='different'
  with self.assertRaises(j.GuardError):self.apply()
 def test_missing_required_resolution_question(self):
  self.issue['fields']['resolution']=None
  with self.assertRaisesRegex(j.NeedInput,"Resolution.*blank"):j.build_plan(CFG,'TEST-42',self.issue,self.transitions,self.source)
 def test_missing_required_summary_question(self):
  self.transitions[0]['fields']['summary']={'name':'Summary','required':True,'schema':{'type':'string'}};self.issue['fields']['summary']=''
  with self.assertRaisesRegex(j.NeedInput,'Summary'):j.build_plan(CFG,'TEST-42',self.issue,self.transitions,self.source)
 def test_required_populated_values_carried(self):
  for key,typ in [('reporter','user'),('customfield_70006','array')]:self.transitions[0]['fields'][key]={'name':key,'required':True,'schema':{'type':typ,'items':'string'}}
  plan=j.build_plan(CFG,'TEST-42',self.issue,self.transitions,self.source)
  self.assertEqual(plan['payload']['fields']['reporter'],{'name':'synthetic-user'});self.assertEqual(plan['payload']['fields']['customfield_70006'],['synthetic-spec'])
 def test_payload_tampering_cannot_write_description(self):
  self.plan['payload']['fields'][R]='Unwanted rewrite'
  with self.assertRaises(j.GuardError):self.apply()
  self.assertEqual(self.fake.writes,0)
 def test_required_metadata_change_requires_new_plan(self):
  self.fake.transitions[0]['fields']['summary']={'name':'Summary','required':True,'schema':{'type':'string'}}
  with self.assertRaises(j.GuardError):self.apply()
  self.assertEqual(self.fake.writes,0)
 def test_unknown_response_committed_reconciles_without_retry(self):
  self.fake.mode='uncertain-after';result=self.apply();self.assertTrue(result['reconciled_after_uncertain_response']);self.assertEqual(self.fake.writes,1);self.assertFalse(self.apply()['wrote']);self.assertEqual(self.fake.writes,1)
 def test_unknown_response_uncommitted_never_retries(self):
  self.fake.mode='uncertain-before'
  with self.assertRaises(j.UncertainOutcome):self.apply()
  with self.assertRaises(j.UncertainOutcome):self.apply()
  self.assertEqual(self.fake.writes,1)
 def test_negative_preserves_blank_metadata_and_no_resolution_submission(self):
  issue,transitions,source=fixture(True);plan=j.build_plan(CFG,'TEST-42',issue,transitions,source);fake=FakeJira(issue,transitions)
  self.assertEqual(set(plan['payload']['fields']),{V,D});result=self.apply(plan,source,fake);self.assertEqual(result['status'],'Resolved - No Change');self.assertIsNone(fake.issue['fields'][I]);self.assertIsNone(fake.issue['fields'][C])
 def test_audit_is_read_only(self):
  self.apply();before=self.fake.writes;result=j.audit_votes(CFG,jira=self.fake,snapshot_reader=lambda _:self.source);self.assertTrue(result['ok']);self.assertEqual(self.fake.writes,before)
 def test_unrelated_conflict_not_a_blocker(self):
  source=copy.deepcopy(self.source);source['conflicts']=[{'issue':'TEST-99','code':'ambiguous','message':'Other issue'}];self.assertTrue(self.apply(source=source)['ok'])
 def test_global_conflict_blocks(self):
  source=copy.deepcopy(self.source);source['conflicts']=[{'issue':None,'code':'ambiguous','message':'Global'}]
  with self.assertRaises(j.NeedInput):self.apply(source=source)
 def test_empty_mover_and_bool_counts_rejected(self):
  source=copy.deepcopy(self.source);source['votes'][0]['mover']=' '
  with self.assertRaises(j.GuardError):j.source_vote(source,CFG,'TEST-42')
  source=copy.deepcopy(self.source);source['votes'][0]['for']=True
  with self.assertRaises(j.NeedInput):j.source_vote(source,CFG,'TEST-42')
 def test_wrong_review_hash_rejected(self):
  with self.assertRaises(j.GuardError):j.apply_plan(self.plan,'bad',self.path,self.fake,lambda _:self.source)
  self.assertEqual(self.fake.writes,0)
 def test_prepare_existing_recording_is_idempotent(self):
  self.apply();plan=j.build_plan(CFG,'TEST-42',self.fake.issue,[],self.source);self.assertEqual(plan['state'],'already_recorded');self.assertIsNone(plan['payload'])
 def test_existing_different_tally_blocks_prepare(self):
  self.issue['fields'][V]='Alex Example / Taylor Sample : 6-0-1'
  with self.assertRaisesRegex(j.NeedInput,'different.*resolution vote'):j.build_plan(CFG,'TEST-42',self.issue,self.transitions,self.source)
 def test_existing_different_date_blocks_prepare(self):
  self.issue['fields'][D]='2029-01-15'
  with self.assertRaisesRegex(j.NeedInput,'different vote date'):j.build_plan(CFG,'TEST-42',self.issue,self.transitions,self.source)
 def test_matching_partial_metadata_can_transition(self):
  self.issue['fields'][V]='Alex Example / Taylor Sample: 7-0-1'
  plan=j.build_plan(CFG,'TEST-42',self.issue,self.transitions,self.source);fake=FakeJira(self.issue,self.transitions)
  self.assertTrue(self.apply(plan,self.source,fake)['ok'])
 def test_source_revalidated_after_metadata(self):
  calls=[]
  def reader(_):
   source=copy.deepcopy(self.source);calls.append(True)
   if len(calls)==2:
    source['votes'][0]['for']=8;source['votes'][0]['vote']='Alex Example / Taylor Sample : 8-0-1'
   return source
  with self.assertRaises(j.GuardError):j.apply_plan(self.plan,j.digest(self.plan),self.path,self.fake,reader)
  self.assertEqual(len(calls),2);self.assertEqual(self.fake.writes,0)
 def test_multiple_votes_for_one_issue_block(self):
  source=copy.deepcopy(self.source);source['votes'].append(copy.deepcopy(source['votes'][0]))
  with self.assertRaises(j.NeedInput):self.apply(source=source)

class BrowserGuardTests(unittest.TestCase):
 @unittest.skipUnless(shutil.which('node'),'Node is needed for the mocked browser-JavaScript checks')
 def test_generated_browser_guards(self):
  class Capture(j.JiraClient):
   def evaluate(self,expression):return expression
  fields={'updated':'before','status':{'id':'open'},'resolution':{'id':'positive','name':'Persuasive'},'custom_text':'Exact text\r\nSHOULD stay.','vote':None,'date':None}
  plan={'issue':'TEST-42','field_map':{'vote':'vote','date':'date'},'before_fields':fields}
  payload={'transition':{'id':'synthetic-transition'},'fields':{'vote':'Alex Example / Taylor Sample : 7-0-1','date':'2030-01-15','resolution':{'id':'positive'}}}
  expression=Capture({}).guarded_transition(plan,payload)
  cases=[('success',copy.deepcopy(fields),200,1),('text_changed',dict(fields,custom_text='Changed'),200,0),('timestamp_changed',dict(fields,updated='after'),200,0),('status_changed',dict(fields,status={'id':'other'}),200,0),('read_failed',copy.deepcopy(fields),401,0)]
  for name,current,status,expected_posts in cases:
   with self.subTest(name=name):
    script='let issue='+json.dumps({'fields':current})+';let posts=0;globalThis.fetch=async(path,options)=>{if(!path.startsWith("/rest/api/2/issue/TEST-42"))throw new Error("Unexpected URL");if(!options)return {status:'+str(status)+',json:async()=>issue};posts++;return {status:204,text:async()=>""};};const result=await eval('+json.dumps(expression)+');console.log(JSON.stringify({result,posts}));'
    run=subprocess.run(['node','--input-type=module','-'],input=script,text=True,capture_output=True,check=True)
    self.assertEqual(json.loads(run.stdout)['posts'],expected_posts)

if __name__=='__main__':unittest.main(verbosity=2)
