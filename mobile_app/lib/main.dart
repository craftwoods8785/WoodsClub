import 'dart:async';
import 'package:app_links/app_links.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/material.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:url_launcher/url_launcher.dart';
import 'api.dart';

const bg=Color(0xFF05070C), panel=Color(0xFF0D1018), gold=Color(0xFFD6AE65), purple=Color(0xFF7652D8);
final localNotifications=FlutterLocalNotificationsPlugin();

Future<void> _bg(RemoteMessage message) async { await Firebase.initializeApp(); }

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  try {
    await Firebase.initializeApp();
    FirebaseMessaging.onBackgroundMessage(_bg);
    const android=AndroidInitializationSettings('ic_launcher');
    await localNotifications.initialize(const InitializationSettings(android:android));
    const channel=AndroidNotificationChannel('woodsclub_updates','WoodsClub Updates',description:'WoodsClub app notifications',importance:Importance.high);
    await localNotifications.resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>()?.createNotificationChannel(channel);
  } catch (_) {}
  runApp(const WoodsClubApp());
}

class WoodsClubApp extends StatelessWidget {
  const WoodsClubApp({super.key});
  @override Widget build(BuildContext context)=>MaterialApp(
    debugShowCheckedModeBanner:false, title:'WoodsClub',
    theme:ThemeData(brightness:Brightness.dark,scaffoldBackgroundColor:bg,
      colorScheme:ColorScheme.fromSeed(seedColor:purple,brightness:Brightness.dark),useMaterial3:true),
    home:const RootPage());
}

class RootPage extends StatefulWidget { const RootPage({super.key}); @override State<RootPage> createState()=>_RootState(); }
class _RootState extends State<RootPage> {
  final api=WoodsApi(), links=AppLinks(); StreamSubscription? sub; StreamSubscription<RemoteMessage>? messageSub; Map<String,dynamic>? me; bool loading=true; String? error;

  @override void initState(){super.initState();boot();}
  Future<void> boot() async {
    try { final initial=await links.getInitialLink(); if(initial!=null) await handle(initial); } catch(_){}
    sub=links.uriLinkStream.listen(handle);
    if(await api.token()!=null){try{me=await api.me();}catch(_){await api.clearToken();}}
    await pushSetup();
    if(mounted)setState(()=>loading=false);
  }
  Future<void> handle(Uri uri) async {
    if(uri.scheme!='woodsclub'||uri.host!='auth')return;
    final code=uri.queryParameters['code']; if(code==null||code.isEmpty)return;
    try{setState(()=>loading=true);await api.exchange(code);me=await api.me();await pushSetup();}
    catch(e){error=e.toString();}
    finally{if(mounted)setState(()=>loading=false);}
  }
  Future<void> pushSetup() async {
    try{
      final permission=await FirebaseMessaging.instance.requestPermission(alert:true,badge:true,sound:true);
      if(permission.authorizationStatus==AuthorizationStatus.denied)return;
      final token=await FirebaseMessaging.instance.getToken();
      if(token!=null&&await api.token()!=null)await api.registerDevice(token,'1.0.0');
      messageSub ??= FirebaseMessaging.onMessage.listen((message)async{
        final n=message.notification;
        if(n==null)return;
        await localNotifications.show(n.hashCode,n.title,n.body,const NotificationDetails(
          android:AndroidNotificationDetails('woodsclub_updates','WoodsClub Updates',channelDescription:'WoodsClub app notifications',importance:Importance.high,priority:Priority.high),
        ));
      });
      FirebaseMessaging.instance.onTokenRefresh.listen((v)async{if(await api.token()!=null)await api.registerDevice(v,'1.0.0');});
    }catch(_){}
  }
  @override void dispose(){sub?.cancel();messageSub?.cancel();super.dispose();}
  @override Widget build(BuildContext context){
    if(loading)return const Splash();
    if(me==null)return LoginPage(api:api,error:error,onLoggedIn:(v)=>setState(()=>me=v));
    return HomePage(api:api,me:me!,onLogout:()=>setState(()=>me=null));
  }
}

class Splash extends StatelessWidget{const Splash({super.key});@override Widget build(BuildContext c)=>const Scaffold(body:Center(child:Column(mainAxisSize:MainAxisSize.min,children:[LogoMark(size:92),SizedBox(height:22),Text('WOODSCLUB',style:TextStyle(letterSpacing:6,fontWeight:FontWeight.w800,fontSize:18,color:gold)),SizedBox(height:10),Text('Premium community infrastructure',style:TextStyle(color:Colors.white54)),SizedBox(height:28),CircularProgressIndicator(strokeWidth:2)])));}

class LoginPage extends StatelessWidget{
  final WoodsApi api;final String? error;final ValueChanged<Map<String,dynamic>> onLoggedIn;
  const LoginPage({super.key,required this.api,this.error,required this.onLoggedIn});
  @override Widget build(BuildContext c)=>Scaffold(body:Container(
    decoration:const BoxDecoration(gradient:LinearGradient(begin:Alignment.topLeft,end:Alignment.bottomRight,colors:[bg,Color(0xFF11101D),bg])),
    child:Center(child:SingleChildScrollView(padding:const EdgeInsets.all(28),child:Column(children:[
      const LogoMark(size:116),const SizedBox(height:28),const Text('WoodsClub',style:TextStyle(fontSize:42,fontWeight:FontWeight.w900)),
      const SizedBox(height:8),const Text('Your Discord community, in your pocket.',textAlign:TextAlign.center,style:TextStyle(color:Colors.white60,fontSize:16)),
      const SizedBox(height:34),glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        const Text('Continue with Discord',style:TextStyle(fontSize:21,fontWeight:FontWeight.w800)),const SizedBox(height:8),
        const Text('Secure Discord sign-in. Your Discord password never reaches WoodsClub.',style:TextStyle(color:Colors.white54,height:1.4)),
        const SizedBox(height:20),SizedBox(width:double.infinity,child:FilledButton.icon(
          icon:const Icon(Icons.discord),label:const Padding(padding:EdgeInsets.symmetric(vertical:14),child:Text('Sign in with Discord',style:TextStyle(fontWeight:FontWeight.w800))),
          onPressed:()async{try{final u=await api.loginUrl();await launchUrl(Uri.parse(u),mode:LaunchMode.externalApplication);}catch(e){ScaffoldMessenger.of(c).showSnackBar(SnackBar(content:Text(e.toString())));}})),
        if(error!=null)Padding(padding:const EdgeInsets.only(top:14),child:Text(error!,style:const TextStyle(color:Colors.redAccent)))
      ])),const SizedBox(height:22),const Text('WoodsClub • Built for modern communities',style:TextStyle(color:Colors.white30,fontSize:12))
    ])))));

}

class HomePage extends StatefulWidget{
  final WoodsApi api;final Map<String,dynamic> me;final VoidCallback onLogout;
  const HomePage({super.key,required this.api,required this.me,required this.onLogout});
  @override State<HomePage> createState()=>_HomeState();
}
class _HomeState extends State<HomePage>{
  int tab=0;Map<String,dynamic>? feed;
  @override void initState(){super.initState();load();}
  Future<void> load()async{try{feed=await widget.api.notifications();if(mounted)setState((){});}catch(_){}}
  @override Widget build(BuildContext c)=>Scaffold(
    appBar:AppBar(backgroundColor:Colors.transparent,title:const Row(children:[LogoMark(size:34),SizedBox(width:10),Text('WoodsClub',style:TextStyle(fontWeight:FontWeight.w800))]),
      actions:[IconButton(onPressed:load,icon:const Icon(Icons.refresh_rounded)),IconButton(onPressed:()async{await widget.api.logout();widget.onLogout();},icon:const Icon(Icons.logout_rounded))]),
    body:RefreshIndicator(onRefresh:load,child:ListView(padding:const EdgeInsets.fromLTRB(18,10,18,110),children:[if(tab==0)overview(c)else notifications(c)])),
    bottomNavigationBar:NavigationBar(selectedIndex:tab,onDestinationSelected:(v)=>setState(()=>tab=v),destinations:const[
      NavigationDestination(icon:Icon(Icons.grid_view_rounded),label:'Overview'),NavigationDestination(icon:Icon(Icons.notifications_none_rounded),selectedIcon:Icon(Icons.notifications_rounded),label:'Notifications')]));
  Widget overview(BuildContext c){
    final u=(widget.me['user']as Map<String,dynamic>?)??{},e=(widget.me['economy']as Map<String,dynamic>?)??{},p=(widget.me['progression']as Map<String,dynamic>?)??{},pr=(widget.me['premium']as Map<String,dynamic>?)??{};
    return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
      const SizedBox(height:8),Text('Welcome back, '+(u['username']??'Woods Member').toString(),style:const TextStyle(fontSize:28,fontWeight:FontWeight.w900)),
      const SizedBox(height:7),Text(pr['active']==true?'Premium member':'Free member',style:TextStyle(color:pr['active']==true?gold:Colors.white54,fontWeight:FontWeight.w700)),
      const SizedBox(height:22),stat(c,'Network',(e['network']??0).toString()+' WC',Icons.account_balance_wallet_rounded),
      Row(children:[Expanded(child:mini('Wallet',(e['wallet']??0).toString()+' WC')),const SizedBox(width:12),Expanded(child:mini('Bank',(e['bank']??0).toString()+' WC'))]),
      stat(c,'Progression','Level '+(p['level']??1).toString()+' • '+(p['xp']??0).toString()+' XP',Icons.auto_awesome_rounded),
      const SizedBox(height:8),glass(c,const Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text('WOODSCLUB',style:TextStyle(color:gold,fontWeight:FontWeight.w800,letterSpacing:1.2)),SizedBox(height:6),Text('A premium control center for your Discord community.',style:TextStyle(color:Colors.white60))]))
    ]);
  }
  Widget notifications(BuildContext c){
    final list=(feed?['notifications']as List?)?.cast<Map<String,dynamic>>()??[];
    return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
      const SizedBox(height:8),const Text('Notification Center',style:TextStyle(fontSize:30,fontWeight:FontWeight.w900)),
      const SizedBox(height:7),Row(mainAxisAlignment:MainAxisAlignment.spaceBetween,children:[Text((feed?['unread_count']??0).toString()+' unread',style:const TextStyle(color:Colors.white54)),if((feed?['unread_count']??0)>0)TextButton(onPressed:()async{await widget.api.readAll();await load();},child:const Text('Mark all read'))]),const SizedBox(height:16),
      if(list.isEmpty)glass(c,const Center(child:Padding(padding:EdgeInsets.all(30),child:Text('You are all caught up.',style:TextStyle(color:Colors.white54))))),
      for(final n in list)notificationCard(n)
    ]);
  }
  Widget notificationCard(Map<String,dynamic> n){
    final read=n['read']==true;
    return GestureDetector(onTap:()async{if(!read){await widget.api.readNotification(n['id']as int);await load();}},child:Container(
      margin:const EdgeInsets.only(bottom:12),padding:const EdgeInsets.all(17),decoration:BoxDecoration(color:read?panel:const Color(0xFF151522),borderRadius:BorderRadius.circular(20),border:Border.all(color:read?Colors.white10:gold.withOpacity(.35))),
      child:Row(crossAxisAlignment:CrossAxisAlignment.start,children:[Container(width:42,height:42,decoration:BoxDecoration(shape:BoxShape.circle,color:gold.withOpacity(.12)),child:const Icon(Icons.notifications_active_rounded,color:gold)),const SizedBox(width:13),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        Text((n['title']??'').toString(),style:TextStyle(fontWeight:FontWeight.w800,fontSize:16,color:read?Colors.white70:Colors.white)),const SizedBox(height:5),
        Text((n['message']??'').toString(),style:const TextStyle(color:Colors.white54,height:1.35)),const SizedBox(height:9),
        Text((n['created_at']??'').toString(),style:const TextStyle(color:Colors.white30,fontSize:11))
      ]))])));
  }
  Widget stat(BuildContext c,String title,String value,IconData icon)=>Padding(padding:const EdgeInsets.only(bottom:12),child:glass(c,Row(children:[
    Container(width:46,height:46,decoration:BoxDecoration(shape:BoxShape.circle,color:purple.withOpacity(.18)),child:Icon(icon,color:gold)),const SizedBox(width:14),
    Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(title,style:const TextStyle(color:Colors.white54,fontSize:12)),Text(value,style:const TextStyle(fontSize:20,fontWeight:FontWeight.w900))])
  ])));
  Widget mini(String title,String value)=>glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(title,style:const TextStyle(color:Colors.white45,fontSize:12)),const SizedBox(height:5),Text(value,style:const TextStyle(fontWeight:FontWeight.w800))]));
}

Widget glass(BuildContext c,Widget child)=>Container(padding:const EdgeInsets.all(20),decoration:BoxDecoration(color:panel.withOpacity(.88),borderRadius:BorderRadius.circular(24),border:Border.all(color:Colors.white10),boxShadow:[BoxShadow(color:Colors.black.withOpacity(.28),blurRadius:30,offset:const Offset(0,14))]),child:child);

class LogoMark extends StatelessWidget{
  final double size;const LogoMark({super.key,required this.size});
  @override Widget build(BuildContext c)=>Container(width:size,height:size,decoration:BoxDecoration(borderRadius:BorderRadius.circular(size*.25),gradient:const LinearGradient(begin:Alignment.topLeft,end:Alignment.bottomRight,colors:[Color(0xFF0E1017),Color(0xFF1C142C)]),border:Border.all(color:gold.withOpacity(.65),width:1.3),boxShadow:[BoxShadow(color:gold.withOpacity(.14),blurRadius:18)]),child:Center(child:Text('W',style:TextStyle(fontSize:size*.52,fontWeight:FontWeight.w900,fontStyle:FontStyle.italic,color:gold,letterSpacing:-2))));
}
