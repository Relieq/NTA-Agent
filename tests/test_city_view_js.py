"""What the map says about farms / sawmills / quarries."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parents[1] / "nta_agent/dashboard/static/cityview.js"


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_offer_waiting_and_stop(tmp_path):
    f = {"res_sites": [[1, 5, 2201, 31], [2, 5, 2201, 40]], "res_count": {"2201": 3},
         "res_kinds": {"2201": {"cap": 5, "cost": {"timber": 650}, "cond": [[2001, 5], [2002, 3]]}},
         "res_pending": [{"index": 3002, "id": 2201}], "res_building": [{"index": 3003, "id": 2202}],
         "pending": [{"index": 9}], "building": []}
    script = tmp_path / "t.mjs"
    script.write_text(f"""import {{ offer, waiting, stoppable }} from {json.dumps(JS.as_uri())};
const f={json.dumps(f)}, nm=(i)=>"B"+i, low=[{{id:2001,lv:6}},{{id:2002,lv:2}}], ok=[{{id:2001,lv:6}},{{id:2002,lv:3}}];
console.log(JSON.stringify([offer(f,3001,600,low,nm), offer(f,3002,600,low,nm),
 waiting(f,f.res_pending[0],low,nm), waiting(f,f.res_pending[0],ok,nm),
 [3003,3002,9,7].map((i)=>stoppable(f,i))]));""", encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8",
                         check=True).stdout
    here, queued, need, ready, stop = json.loads(out)
    assert here["used"] == 4 and here["full"] is False and here["cost"] == "650 gỗ"
    assert here["need"] == ["B2002 cấp 3 (đang cấp 2)"] and queued is None
    assert "B2002 cấp 3" in need and ready == "chờ đủ tài nguyên"
    assert stop == [{"name": "Xưởng Cưa", "running": True}, {"name": "Nông Trại", "running": False},
                    {"name": "Cứ Điểm", "running": False}, None]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_level_one_land_says_why_nothing_can_be_built(tmp_path):
    script = tmp_path / "t.mjs"
    script.write_text(f"""import {{ tooLow }} from {json.dumps(JS.as_uri())};
console.log(JSON.stringify([{{lv:1,kind:"đá"}},{{lv:2,kind:"đá"}},{{lv:0,kind:""}},{{block:true,lv:0}},null].map(tooLow)));""",
                      encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8",
                         check=True).stdout
    assert json.loads(out) == ["Đất cấp 1 không xây được Mỏ Đá, cần từ cấp 2.", "", "", "", ""]
