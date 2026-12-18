from pathlib import Path as _FFXPath
_FFX_ROOT = str(_FFXPath(__file__).resolve().parents[2]).replace("\\", "/")  # the repository root
# usage: python addnames.py [--auto] < rows.txt   (rows: addr|name|system|note|confidence ; '#' lines ignored)
# --auto: a name already in use gets the address appended (Name_1856c8) instead of aborting
import csv,sys,io
AUTO="--auto" in sys.argv
UPD="--update" in sys.argv   # replace existing curated rows for the same addresses
CUR=_FFX_ROOT + r"/map/curated.csv"; NAMES=_FFX_ROOT + r"/map/names.csv"
cur=list(csv.DictReader(open(CUR,encoding="utf-8")))
have_addr={int(r["address"],16) for r in cur}
have_name={r["name"] for r in cur}
other={}; allrows={}
for r in csv.DictReader(open(NAMES,encoding="utf-8")):
    other[int(r["address"],16)]=r["name"]; allrows[int(r["address"],16)]=r
curmap={int(r["address"],16):r for r in cur}
other_names={v:k for k,v in other.items()}
new=[];bad=0
for line in sys.stdin:
    line=line.strip()
    if not line or line.startswith("#"): continue
    p=[x.strip() for x in line.split("|")]
    if len(p)!=5: print("BAD FIELDS",line); bad+=1; continue
    a=int(p[0],16)
    if UPD:
        old_r=curmap.get(a) or allrows.get(a)
        if old_r is None and "=" in (p[1],p[2],p[3]): print("NO ROW",hex(a)); bad+=1; continue
        if p[1]=="=": p[1]=old_r["name"]
        if p[2]=="=": p[2]=old_r["system"]
        if p[3]=="=": p[3]=old_r["note"]
        elif p[3].startswith("+"): p[3]=(old_r["note"]+"; " if old_r["note"] else "")+p[3][1:].strip()
    name=p[1]
    if a in have_addr and not UPD: print("DUP ADDR",hex(a),name); bad+=1; continue
    if UPD and other.get(a)==name: pass
    elif name in have_name or (name in other_names and other_names[name]!=a):
        if AUTO:
            name="%s_%x"%(name,a); print("renamed",p[1],"->",name)
        else:
            print("DUP NAME",name,hex(a)); bad+=1; continue
    if a in other and not other[a].startswith(("FUN_",)) and other[a]!=name: print("note: overrides",hex(a),other[a],"->",name)
    have_addr.add(a); have_name.add(name)
    new.append({"address":"0x%08x"%a,"name":name,"system":p[2],"note":p[3],"confidence":p[4]})
if bad: print("aborted,",bad,"problems"); sys.exit(1)
if UPD:
    repl={int(r["address"],16):r for r in new}
    out=[repl.pop(int(r["address"],16),r) for r in cur]+list(repl.values())
    with open(CUR,"w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["address","name","system","note","confidence"]); w.writeheader(); [w.writerow(r) for r in out]
    print("updated/added",len(new),"rows; curated now",len(out))
else:
    with open(CUR,"a",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["address","name","system","note","confidence"]); [w.writerow(r) for r in new]
    print("added",len(new),"rows; curated now",len(cur)+len(new))
