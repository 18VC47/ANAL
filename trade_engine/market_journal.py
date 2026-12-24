"""Persistent market context and alert deduplication state."""
import json, os
from datetime import datetime
from config import STATE_DIR, IST, MAX_EMAILS_PER_DAY

class Journal:
    def __init__(self):
        os.makedirs(STATE_DIR,exist_ok=True); self.path=os.path.join(STATE_DIR,'market_journal.json')
        try:
            with open(self.path,encoding='utf-8') as f: self.data=json.load(f)
        except (OSError,ValueError): self.data={'sent':{},'last_scan':None,'snapshots':[],'backtest':None}
    def save(self):
        tmp=self.path+'.tmp'
        with open(tmp,'w',encoding='utf-8') as f: json.dump(self.data,f,indent=2)
        os.replace(tmp,self.path)
    def can_send(self,key):
        today=datetime.now(IST).date().isoformat(); sent=self.data.setdefault('sent',{})
        sent[today]=sent.get(today,[])
        return len(sent[today])<MAX_EMAILS_PER_DAY and not any(x.get('key')==key for x in sent[today])
    def mark_sent(self,key):
        today=datetime.now(IST).date().isoformat(); self.data.setdefault('sent',{}).setdefault(today,[]).append({'key':key,'time':datetime.now(IST).isoformat()}); self.save()
    def record_snapshot(self,snapshot):
        self.data['last_scan']=datetime.now(IST).isoformat(); self.data.setdefault('snapshots',[]).append(snapshot)
        self.data['snapshots']=self.data['snapshots'][-500:]; self.save()
