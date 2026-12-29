import AppHeader from "./AppHeader.js";
import Banners from "./Banners.js";
import OverviewPage from "./OverviewPage.js";
import ArmyPage from "./ArmyPage.js";
import TerritoryPanel from "./TerritoryPanel.js";
import BuildOrderPanel from "./BuildOrderPanel.js";
import CityPanel from "./CityPanel.js";
import ForgePanel from "./ForgePanel.js";
import SmeltPanel from "./SmeltPanel.js";
import EquipmentPanel from "./EquipmentPanel.js";
import HeroPanel from "./HeroPanel.js";
import TalkPanel from "./TalkPanel.js";
import MailPanel from "./MailPanel.js";
import MarketPanel from "./MarketPanel.js";
import BrainChatPanel from "./BrainChatPanel.js";
import IntelPanel from "./IntelPanel.js";
import EventsPanel from "./EventsPanel.js";
import SettingsPanel from "./SettingsPanel.js";
import SetupPanel from "./SetupPanel.js";
import { getJSON } from "../api.js";
import { live, start } from "../live.js";
import { num } from "../words.js";
const { ref, onMounted } = window.Vue;
const TABS=[
 {id:"overview", label:"Tổng quan"}, {id:"army", label:"Quân đội"}, {id:"territory", label:"Lãnh thổ"},
 {id:"build", label:"Xây dựng"}, {id:"gear", label:"Trang bị"}, {id:"hero", label:"Tướng"}, {id:"chat", label:"Ra lệnh"}, {id:"talk", label:"Trò chuyện"}, {id:"mail", label:"Hộp thư"}, {id:"market", label:"Chợ"},
 {id:"advice", label:"Cố vấn"}, {id:"log", label:"Nhật ký"}, {id:"settings", label:"Cài đặt"},
];
const OLD={intel:"advice", setup:"settings"};   // tab ids of the previous layout
function loadTab(){ try{ const t=localStorage.getItem("nta.tab"), id=OLD[t]||t;
 return TABS.some(x=>x.id===id) ? id : "overview"; }catch(e){ return "overview"; } }
export default {
 components:{ AppHeader, Banners, OverviewPage, ArmyPage, TerritoryPanel,
  BuildOrderPanel, CityPanel, ForgePanel, SmeltPanel, EquipmentPanel, HeroPanel, TalkPanel, MailPanel, MarketPanel, BrainChatPanel, IntelPanel, EventsPanel, SettingsPanel, SetupPanel },
 setup(){
  const activeTab=ref(loadTab()), firstRun=ref(false);
  function select(id){ activeTab.value=id; try{ localStorage.setItem("nta.tab", id); }catch(e){} window.scrollTo(0,0); }
  start();
  // Packaged app, first run: land on the setup steps until every one passes.
  onMounted(async ()=>{ const s=await getJSON("/api/setup");
   if(s && s.packaged && !s.ready){ firstRun.value=true; activeTab.value="settings"; }; });
  return { TABS, firstRun, activeTab, select, live, num };
 },
 template:`<div><AppHeader :tabs="TABS" :active="activeTab" @select="select"/>
  <main class="wrap" :class="{full:activeTab==='territory'}">
   <Banners @go="select"/>
   <OverviewPage v-if="activeTab==='overview'" @go="select"/>
   <ArmyPage v-if="activeTab==='army'"/>
   <div v-show="activeTab==='territory'"><TerritoryPanel/></div>
   <div v-if="activeTab==='build'" class="col big"><h1>Xây dựng</h1>
    <div class="two"><BuildOrderPanel/><CityPanel/></div></div>
   <div v-if="activeTab==='gear'" class="col big">
    <div class="row apart"><h1>Trang bị</h1><span v-if="live.state" class="lead"><b>{{ num(live.state.resources.iron) }}</b> <span class="mu">sắt</span>, <b>{{ num(live.state.resources.fixator) }}</b> <span class="mu">máy cố định</span></span></div>
    <div class="split"><ForgePanel class="wide"/><div class="col big side"><SmeltPanel/><EquipmentPanel/></div></div></div>
   <HeroPanel v-if="activeTab==='hero'"/>
   <div v-show="activeTab==='chat'" class="col big"><h1>Ra lệnh</h1><BrainChatPanel/></div>
   <div v-show="activeTab==='talk'" class="col big"><h1>Trò chuyện</h1><TalkPanel/></div>
   <MailPanel v-if="activeTab==='mail'"/>
   <MarketPanel v-if="activeTab==='market'"/>
   <IntelPanel v-if="activeTab==='advice'" @go="select"/>
   <EventsPanel v-if="activeTab==='log'"/>
   <div v-if="activeTab==='settings'" class="col big"><h1>Cài đặt</h1><SetupPanel v-if="firstRun"/><SettingsPanel :setup="!firstRun"/></div>
  </main></div>`
};
