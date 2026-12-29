"""How the dashboard says things (static/words.js), run in Node."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

WORDS = Path("nta_agent/dashboard/static/words.js").resolve()
MAP = Path("nta_agent/dashboard/static/map.js").resolve()
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")


def _run(body):
    js = (f"import * as W from {json.dumps(WORDS.as_uri())};import * as M from {json.dumps(MAP.as_uri())};"
          f"const out={{}};{body};console.log(JSON.stringify(out));")
    r = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True,
                       encoding="utf-8", timeout=30, check=True)
    return json.loads(r.stdout)


def test_durations():
    out = _run("out.d=[5,60,3600,5400,-3].map(W.dur)")
    assert out["d"] == ["dưới 1 phút", "1 phút", "1 giờ", "1 giờ 30 phút", "dưới 1 phút"]


def test_armies_keep_one_row_each_whatever_order_the_server_sends():
    out = _run("const n=(l)=>W.byName(l.map((x,i)=>({uid:i,name:x}))).map(a=>a.name);"
               "out.a=n(['Đội 10','Đội 2','D1','CT','Đội 1']); out.b=n(['Đội 1','CT','Đội 2','Đội 10','D1'])")
    assert out["a"] == out["b"] == ["CT", "D1", "Đội 1", "Đội 2", "Đội 10"]


def test_a_busy_agent_says_so():
    out = _run("const b={what:'occupy_cell',since:100}; out.b=[104,142,230].map(n=>W.busyText(b,n));"
               "out.x=W.busyText({what:'dig',since:0},20); out.n=W.busyText(null,5)")
    assert out["b"] == ["", "Đang chọn ô để đánh, đã 42 giây", "Đang chọn ô để đánh, đã 2 phút"]
    assert out["x"] == "Đang tính toán, đã 20 giây" and out["n"] == ""


def test_every_army_activity_reads_as_a_sentence():
    out = _run("""
      const rally={cell:0,xy:[5,6],members:[{name:'Đội 1',arrived:true},{name:'Đội 2',arrived:false}]};
      const act=(d)=>({updated_at:100,rally,armies:{u:d}}), a={uid:'u',index:1201,state:0};
      const f=(d,now=100)=>W.doing(a,act(d),now,4);
      out.march=f({kind:'march',to:[9,9],stops:1,why:'rally',left_s:600},400);
      out.late=f({kind:'march',to:[9,9],stops:0,why:null,left_s:10},400);
      out.wait=f({kind:'wait_rally'}); out.level=f({kind:'level',pawns:3,left_s:7200});
      out.idle=f({kind:'idle'}); out.old=W.doing(a,null,0,0);
      out.gone=W.doing({...a,state:1},act({kind:'busy',state:'hành quân'}),100,4);
    """)
    assert out["march"]["text"] == "Đang tới (9, 9)" and out["march"]["left"] == "5 phút"
    assert out["march"]["why"] == "Hội quân để đánh ô cấp 4 (5, 6). Qua 1 điểm trung chuyển"
    assert out["late"]["left"] == "sắp tới"
    assert out["wait"]["why"] == "Đợi Đội 2 để đánh ô cấp 4 (5, 6)"
    assert out["level"]["left"] == "2 giờ" and "3 lính" in out["level"]["why"]
    assert out["gone"]["text"] == "Đang hành quân từ (1, 2)"
    assert out["idle"]["text"] == "Rảnh tại (1, 2)"
    assert out["old"]["text"] == "Rảnh tại (1, 2)"      # an agent that writes no activity yet


def test_why_a_cell_was_left_alone():
    out = _run("""
      const w=(v,max=0)=>W.whyCell(v&&{at:0,...v},{lv:3},max);
      out.none=w(null); out.taken=w({why:'taken'}); out.prot=w({why:'protected',until:3600}); out.lose=w({why:'lose',loss:100}); out.dear=w({why:'win',loss:12.2});
      out.ok=w({why:'win',loss:12.2},20); out.avoid=w({why:'avoid',monster:4110});
      out.group=w({why:'lose',loss:100,group_until:3600}); out.rock=W.whyCell(null,{block:true},0);
    """)
    assert out["none"].startswith("Chưa có dự đoán")
    assert "bảo hộ" in out["prot"] and "ngày" in out["prot"]
    assert out["taken"].startswith("Đội của bạn đang tới hoặc đang đánh")
    assert "đều thua" in out["lose"] and "mất khoảng 13%" in out["dear"]
    assert "chọn ô khác tốt hơn" in out["ok"] and "4110" in out["avoid"]
    assert "Cả nhóm" in out["group"] and out["rock"].startswith("Địa hình")


def test_events_in_words_and_unknown_ones_are_not_hidden():
    out = _run("""
      W.nameArmies([{uid:'17',name:'Đội 1'}]);
      const e=(kind,detail)=>W.eventLine({kind,detail});
      out.route=e('route',{armies:['17'],dest_xy:[1,2],stops_xy:[[3,4]],attack:true});
      out.refused=e('occupy_refused',{ecode:'500081',target_xy:[1,2]});
      out.trip=e('level_trip',{army:'Đội 1',pawns:2,stay_min:50});
      out.err=e('some_new_error',{reason:'hết vàng'}); out.obj=e('new_thing',{a:1});
      out.broken=e('route',null); out.sum=e('error_summary',{total:3,by_ecode:{'500019:':3}});
      out.tick=W.eventLine({kind:'tick',i:4,fired:['occupy']});
    """)
    assert out["route"] == ["Di chuyển", "Đội 1 đi đánh (1, 2), dừng ở (3, 4)"]
    assert "đã đủ số đội" in out["refused"][1] and "50 phút" in out["trip"][1]
    assert out["err"] == ["Lỗi", "some_new_error: hết vàng"]
    assert out["obj"] == ["Khác", 'new_thing: {"a":1}']
    assert out["broken"][0] == "Di chuyển"
    assert "500019 3 lần" in out["sum"][1] and out["tick"][1] == "Lượt 4: occupy"


def test_map_geometry():
    out = _run("""
      out.p=[M.progress({need_s:100,ends_at:150},100),M.progress({need_s:100,ends_at:50},100),M.progress({need_s:0},1)];
      out.steps=[60,20,5].map(M.labelStep);
      out.hull=M.hull([[0,0],[2,0],[2,2],[0,2],[1,1]]).length;
      const v={layers:{},marks:{},route:[],draftForts:[]}, m=new M.TerrMap(v,()=>null,()=>''); m.mx=10;m.my=10;
      out.zone=[[4,10],[3,10],[17,10],[18,10],[11,17],[7,7],[6,7]].map(p=>m.inZone6(...p));
    """)
    assert out["p"] == [0.5, 1, 1] and out["steps"] == [1, 5, 20] and out["hull"] == 4
    # 6 steps from the 2x2 city, counted along the grid
    assert out["zone"] == [True, False, True, False, True, True, False]
