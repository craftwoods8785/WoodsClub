import 'dart:async';
import 'dart:ui';
import 'package:app_links/app_links.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher/url_launcher.dart';
import 'api.dart';

const bg=Color(0xFF02040D),panel=Color(0xCC070B22),gold=Color(0xFFBFA7FF),purple=Color(0xFF7C3AED),blue=Color(0xFF2563EB);
final ValueNotifier<String> globalSeasonTheme=ValueNotifier<String>('default');
final notificationsPlugin=FlutterLocalNotificationsPlugin();
const woodsclubChannel=AndroidNotificationChannel(
  'woodsclub_default',
  'WoodsClub Notifications',
  description:'WoodsClub announcements and alerts',
  importance:Importance.high,
);

Future<void> openNotificationActionUrl(String? rawUrl) async {
  final value=(rawUrl??'').trim();
  if(value.isEmpty)return;
  final uri=Uri.tryParse(value);
  if(uri==null || !(uri.scheme=='https' || uri.scheme=='http') || uri.host.isEmpty){
    debugPrint('WoodsClub ignored invalid notification action URL.');
    return;
  }
  try{
    final opened=await launchUrl(uri,mode:LaunchMode.externalApplication);
    if(!opened)debugPrint('WoodsClub could not launch notification action URL: $value');
  }catch(e){
    debugPrint('WoodsClub notification action URL launch failed: $e');
  }
}

Future<void> initLocalNotifications({bool requestPermission=false}) async {
  const settings=InitializationSettings(
    android:AndroidInitializationSettings('@mipmap/ic_launcher'),
  );
  await notificationsPlugin.initialize(
    settings:settings,
    onDidReceiveNotificationResponse:(response){
      unawaited(openNotificationActionUrl(response.payload));
    },
  );
  final android=notificationsPlugin.resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>();
  await android?.createNotificationChannel(woodsclubChannel);
  if(requestPermission) await android?.requestNotificationsPermission();
}

Future<void> showWoodsNotification(RemoteMessage message) async {
  final n=message.notification;
  final title=n?.title ?? message.data['title']?.toString() ?? 'WoodsClub';
  final body=n?.body ?? message.data['body']?.toString() ?? '';
  if(title.isEmpty && body.isEmpty)return;
  await notificationsPlugin.show(
    id:message.messageId?.hashCode ?? DateTime.now().millisecondsSinceEpoch.remainder(1<<31),
    title:title,
    body:body,
    payload:(message.data['action_url']??'').toString(),
    notificationDetails:const NotificationDetails(
      android:AndroidNotificationDetails(
        'woodsclub_default',
        'WoodsClub Notifications',
        channelDescription:'WoodsClub announcements and alerts',
        importance:Importance.high,
        priority:Priority.high,
      ),
    ),
  );
}

@pragma('vm:entry-point')
Future<void> firebaseBackground(RemoteMessage message) async {
  await Firebase.initializeApp();
  await initLocalNotifications();
  if(message.notification==null) await showWoodsNotification(message);
}

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await Firebase.initializeApp();
  FirebaseMessaging.onBackgroundMessage(firebaseBackground);
  await initLocalNotifications();
  try { final selected=await WoodsApi().theme(); globalSeasonTheme.value=(selected['theme']??'default').toString(); } catch (_) {}
  await FirebaseMessaging.instance.setAutoInitEnabled(true);
  runApp(const WoodsClubApp());
}

class WoodsClubApp extends StatelessWidget{
  const WoodsClubApp({super.key});
  @override Widget build(BuildContext c)=>MaterialApp(
    debugShowCheckedModeBanner:false,title:'WoodsClub',
    theme:ThemeData(
      brightness:Brightness.dark,
      scaffoldBackgroundColor:Colors.transparent,
      useMaterial3:true,
      colorScheme:ColorScheme.fromSeed(seedColor:purple,brightness:Brightness.dark),
      appBarTheme:const AppBarTheme(backgroundColor:Colors.transparent,elevation:0,centerTitle:false),
      inputDecorationTheme:InputDecorationTheme(
        filled:true,fillColor:Color(0xB80A1030),
        border:OutlineInputBorder(borderRadius:BorderRadius.all(Radius.circular(16)),borderSide:BorderSide(color:Colors.white10)),
        enabledBorder:OutlineInputBorder(borderRadius:BorderRadius.all(Radius.circular(16)),borderSide:BorderSide(color:Colors.white10)),
        focusedBorder:OutlineInputBorder(borderRadius:BorderRadius.all(Radius.circular(16)),borderSide:BorderSide(color:purple)),
        contentPadding:EdgeInsets.symmetric(horizontal:16,vertical:15),
      ),
      filledButtonTheme:FilledButtonThemeData(style:FilledButton.styleFrom(
        backgroundColor:purple,foregroundColor:Colors.white,
        shape:RoundedRectangleBorder(borderRadius:BorderRadius.all(Radius.circular(16))),
        minimumSize:const Size(0,50),
      )),
      outlinedButtonTheme:OutlinedButtonThemeData(style:OutlinedButton.styleFrom(
        foregroundColor:Colors.white,side:BorderSide(color:purple.withOpacity(.55)),
        shape:RoundedRectangleBorder(borderRadius:BorderRadius.all(Radius.circular(16))),
        minimumSize:const Size(0,50),
      )),
      navigationBarTheme:NavigationBarThemeData(
        backgroundColor:Color(0xE6070B20),indicatorColor:purple.withOpacity(.38),
        labelTextStyle:MaterialStatePropertyAll(TextStyle(fontWeight:FontWeight.w700,fontSize:11)),
      ),
    ),
    builder:(context,child)=>GalaxyBackdrop(child:child??const SizedBox()),home:const RootPage());
}

class RootPage extends StatefulWidget{const RootPage({super.key});@override State<RootPage> createState()=>_RootState();}
class _RootState extends State<RootPage>{
  final api=WoodsApi(),links=AppLinks();StreamSubscription? sub;Timer? themeRefresh;Map<String,dynamic>? me;bool loading=true;String? error;
  @override void initState(){super.initState();boot();}
  Future<void> boot()async{
    try{final u=await links.getInitialLink();if(u!=null)await handle(u);}catch(_){}
    sub=links.uriLinkStream.listen(handle);
    themeRefresh=Timer.periodic(const Duration(seconds:60),(_)=>refreshGlobalTheme());
    if(await api.token()!=null){try{me=await api.me();}catch(_){await api.clearToken();}}
    if(mounted)setState(()=>loading=false);
  }
  Future<void> refreshGlobalTheme()async{try{final selected=await api.theme();final next=(selected['theme']??'default').toString();if(next!=globalSeasonTheme.value)globalSeasonTheme.value=next;}catch(_){}}
  Future<void> handle(Uri u)async{
    if(u.scheme!='woodsclub'||u.host!='auth')return;
    final code=u.queryParameters['code'];if(code==null||code.isEmpty)return;
    try{setState(()=>loading=true);await api.exchange(code);me=await api.me();}catch(e){error=e.toString();}
    finally{if(mounted)setState(()=>loading=false);}
  }
  @override void dispose(){sub?.cancel();themeRefresh?.cancel();super.dispose();}
  @override Widget build(BuildContext c){
    if(loading)return const Splash();
    if(me==null)return LoginPage(api:api,error:error,onLoggedIn:(v)=>setState(()=>me=v));
    return HomePage(api:api,me:me!,onLogout:()=>setState(()=>me=null));
  }
}

class Splash extends StatelessWidget{const Splash({super.key});@override Widget build(BuildContext c)=>const Scaffold(body:Center(child:Column(mainAxisSize:MainAxisSize.min,children:[LogoMark(size:92),SizedBox(height:22),Text('WOODSCLUB',style:TextStyle(letterSpacing:6,fontWeight:FontWeight.w800,fontSize:18,color:gold)),SizedBox(height:10),Text('Community control center',style:TextStyle(color:Colors.white54)),SizedBox(height:28),CircularProgressIndicator(strokeWidth:2)])));}

class LoginPage extends StatelessWidget{
  final WoodsApi api;final String? error;final ValueChanged<Map<String,dynamic>> onLoggedIn;
  const LoginPage({super.key,required this.api,this.error,required this.onLoggedIn});
  @override Widget build(BuildContext c)=>Scaffold(body:Container(
    decoration:const BoxDecoration(color:Colors.transparent),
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
      ])),const SizedBox(height:22),const Text('WoodsClub • Made by Himanshu',style:TextStyle(color:Colors.white30,fontSize:12))
    ])))));

}

class HomePage extends StatefulWidget{
  final WoodsApi api;final Map<String,dynamic> me;final VoidCallback onLogout;
  const HomePage({super.key,required this.api,required this.me,required this.onLogout});
  @override State<HomePage> createState()=>_HomeState();
}
class _HomeState extends State<HomePage>{
  int tab=0;Map<String,dynamic>? feed;Map<String,dynamic>? servers;Map<String,dynamic>? leaderboard;bool loading=false;
  @override void initState(){super.initState();_bootHome();}
  Future<void> _bootHome()async{
    unawaited(_push());
    final p=await SharedPreferences.getInstance();
    if(p.getBool('refresh_on_open')??true)await load();
  }
  Future<void> _push()async{
    try{await initLocalNotifications();}catch(e){
      debugPrint('WoodsClub notifications init failed: $e');
    }

    try{
      await FirebaseMessaging.instance.setAutoInitEnabled(true);

      Future<void> register(String token)async{
        if(token.isEmpty)return;
        for(int attempt=0;attempt<5;attempt++){
          try{
            await widget.api.registerDevice(token,'1.4.0+8');
            debugPrint('WoodsClub FCM device registration succeeded.');
            return;
          }catch(e){
            debugPrint('WoodsClub FCM device registration attempt ${attempt+1} failed: $e');
            if(attempt<4)await Future.delayed(Duration(seconds:2));
          }
        }
      }

      // Firebase recommends requesting notification permission before retrieving
      // the registration token on Android 13+.
      try{
        final settings=await FirebaseMessaging.instance.requestPermission(
          alert:true,badge:true,sound:true,
        );
        debugPrint('WoodsClub notification authorization: ${settings.authorizationStatus}');
      }catch(e){
        debugPrint('WoodsClub notification permission request failed: $e');
      }

      FirebaseMessaging.instance.onTokenRefresh.listen((x)async{
        if(x.isEmpty)return;
        await register(x);
      });

      String? token;
      for(int attempt=0;attempt<12;attempt++){
        try{
          token=await FirebaseMessaging.instance.getToken();
          if(token!=null&&token.isNotEmpty)break;
        }catch(e){
          debugPrint('WoodsClub FCM getToken attempt ${attempt+1} failed: $e');
        }
        if(attempt<11)await Future.delayed(Duration(seconds:1));
      }

      if(token!=null&&token.isNotEmpty){
        await register(token);
        debugPrint('WoodsClub FCM token acquired and registered with the authenticated WoodsClub account.');
      }else{
        debugPrint('WoodsClub FCM getToken returned no token after all retries.');
        // Without a token, push delivery is unavailable until FCM registration succeeds.
        // The app will retry when it next opens; existing in-app notifications remain available.
      }
    }catch(e){
      debugPrint('WoodsClub FCM setup failed: $e');
    }

    FirebaseMessaging.onMessage.listen((m)async{
      try{await showWoodsNotification(m);}catch(e){
        debugPrint('WoodsClub foreground notification display failed: $e');
      }
      await load();
    });
    FirebaseMessaging.onMessageOpenedApp.listen((message)async{
      await openNotificationActionUrl(message.data['action_url']?.toString());
      await load();
    });

    // FCM delivers a tap on a notification that launched a terminated app here.
    try{
      final initial=await FirebaseMessaging.instance.getInitialMessage();
      if(initial!=null){
        await openNotificationActionUrl(initial.data['action_url']?.toString());
      }
    }catch(e){
      debugPrint('WoodsClub initial notification action handling failed: $e');
    }
  }

  Future<void> load()async{
    final results=await Future.wait<Map<String,dynamic>?>([
      widget.api.notifications().then<Map<String,dynamic>?>((v)=>v).catchError((_)=>null),
      widget.api.servers().then<Map<String,dynamic>?>((v)=>v).catchError((_)=>null),
      widget.api.leaderboard().then<Map<String,dynamic>?>((v)=>v).catchError((_)=>null),
    ]);
    if(!mounted)return;
    setState((){if(results[0]!=null)feed=results[0];if(results[1]!=null)servers=results[1];if(results[2]!=null)leaderboard=results[2];});
  }
  @override Widget build(BuildContext c)=>Scaffold(
    appBar:AppBar(backgroundColor:Colors.transparent,title:const Row(children:[LogoMark(size:34),SizedBox(width:10),Text('WoodsClub',style:TextStyle(fontWeight:FontWeight.w800))]),actions:[IconButton(onPressed:load,icon:const Icon(Icons.refresh_rounded),tooltip:'Refresh'),IconButton(onPressed:()=>Navigator.push(c,MaterialPageRoute(builder:(_)=>ProfilePage(api:widget.api,me:widget.me,onLogout:widget.onLogout))),icon:const Icon(Icons.account_circle_outlined),tooltip:'Profile')]),
    body:RefreshIndicator(onRefresh:load,child:ListView(padding:const EdgeInsets.fromLTRB(18,8,18,110),children:[
      if(tab==0)overview(c),if(tab==1)ServersView(api:widget.api,servers:servers),if(tab==2)LeaderboardView(data:leaderboard),if(tab==3)EconomyView(api:widget.api,me:widget.me),if(tab==4)NotificationView(api:widget.api,feed:feed,onReload:load)
    ])),
    bottomNavigationBar:_glassNavigationBar());
  Widget _glassNavigationBar(){
    const labels=['Home','Servers','Rankings','Economy','Alerts'];
    const icons=[Icons.grid_view_rounded,Icons.dns_rounded,Icons.emoji_events_rounded,Icons.account_balance_wallet_rounded,Icons.notifications_none_rounded];
    return SafeArea(top:false,child:Padding(padding:const EdgeInsets.fromLTRB(14,0,14,8),child:ClipRRect(
      borderRadius:BorderRadius.circular(26),child:BackdropFilter(filter:ImageFilter.blur(sigmaX:20,sigmaY:20),child:Container(
        height:72,decoration:BoxDecoration(color:const Color(0xD9080B20),borderRadius:BorderRadius.circular(26),border:Border.all(color:gold.withOpacity(.20)),boxShadow:[BoxShadow(color:purple.withOpacity(.16),blurRadius:24)]),
        child:Row(children:[for(int i=0;i<labels.length;i++)Expanded(child:InkWell(
          borderRadius:BorderRadius.circular(22),onTap:()=>setState(()=>tab=i),
          child:AnimatedContainer(duration:const Duration(milliseconds:220),curve:Curves.easeOut,margin:const EdgeInsets.symmetric(horizontal:3,vertical:7),
            decoration:BoxDecoration(color:tab==i?purple.withOpacity(.42):Colors.transparent,borderRadius:BorderRadius.circular(20)),
            child:Column(mainAxisAlignment:MainAxisAlignment.center,children:[Icon(icons[i],size:23,color:tab==i?gold:Colors.white70),const SizedBox(height:4),Text(labels[i],style:TextStyle(fontSize:10,fontWeight:FontWeight.w800,color:tab==i?Colors.white:Colors.white70))]),
          ),
        ))]),
      )),
    )));
  }
  Widget overview(BuildContext c){
    final u=(widget.me['user']as Map?)??widget.me,e=(widget.me['economy']as Map?)??{},p=(widget.me['progression']as Map?)??{},pr=(widget.me['premium']as Map?)??{};
    final premium=pr['active']==true;
    return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
      const SizedBox(height:6),
      Container(padding:const EdgeInsets.all(22),decoration:BoxDecoration(
        borderRadius:BorderRadius.circular(28),
        gradient:const LinearGradient(begin:Alignment.topLeft,end:Alignment.bottomRight,colors:[Color(0xFF171326),Color(0xFF0B0D14),Color(0xFF12101B)]),
        border:Border.all(color:gold.withOpacity(.28)),
        boxShadow:[BoxShadow(color:purple.withOpacity(.14),blurRadius:40,offset:Offset(0,16))]),
        child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
          Row(children:[
            ClipRRect(borderRadius:BorderRadius.circular(22),child:u['avatar']!=null?Image.network(u['avatar'],width:64,height:64,fit:BoxFit.cover,errorBuilder:(_,__,___)=>const LogoMark(size:64)):const LogoMark(size:64)),
            const SizedBox(width:16),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
              Text('Welcome back',style:const TextStyle(color:Colors.white54,fontSize:12,fontWeight:FontWeight.w700,letterSpacing:1)),
              const SizedBox(height:4),Text('${u['discord_username'] ?? u['username'] ?? 'Woods Member'}',style:const TextStyle(fontSize:25,fontWeight:FontWeight.w900)),
              const SizedBox(height:4),Text(premium?'✦ Premium member':'WoodsClub member',style:TextStyle(color:premium?gold:Colors.white54,fontWeight:FontWeight.w700))
            ]))
          ]),
          const SizedBox(height:22),Text('YOUR NETWORK',style:const TextStyle(color:gold,fontSize:11,fontWeight:FontWeight.w900,letterSpacing:1.5)),
          const SizedBox(height:5),Text('${e['network']??0} WC',style:const TextStyle(fontSize:34,fontWeight:FontWeight.w900)),
          const SizedBox(height:5),const Text('Wallet + Bank • Global WoodsClub economy',style:TextStyle(color:Colors.white54,fontSize:12))
        ])),
      const SizedBox(height:14),
      Row(children:[
        Expanded(child:statTile('Wallet','${e['wallet']??0} WC',Icons.account_balance_wallet_outlined)),
        const SizedBox(width:10),Expanded(child:statTile('Bank','${e['bank']??0} WC',Icons.savings_outlined))
      ]),
      Row(children:[
        Expanded(child:statTile('Level','${p['level']??1}',Icons.auto_awesome_rounded)),
        const SizedBox(width:10),Expanded(child:statTile('XP','${p['xp']??0}',Icons.bolt_rounded))
      ]),
      const SizedBox(height:4),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        Row(children:[const Icon(Icons.flash_on_rounded,color:gold),const SizedBox(width:10),const Expanded(child:Text('Quick Access',style:TextStyle(fontSize:18,fontWeight:FontWeight.w800)))]),
        const SizedBox(height:12),
        Row(children:[
          Expanded(child:quick(c,'Servers',Icons.dns_rounded,()=>setState(()=>tab=1))),
          const SizedBox(width:8),Expanded(child:quick(c,'Rankings',Icons.emoji_events_rounded,()=>setState(()=>tab=2))),
          const SizedBox(width:8),Expanded(child:quick(c,'Economy',Icons.account_balance_rounded,()=>setState(()=>tab=3)))
        ])
      ])),
      const SizedBox(height:14),
      woodsClubSystems(c),
      const SizedBox(height:14),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        Row(children:[const Icon(Icons.auto_awesome_rounded,color:gold),const SizedBox(width:10),const Expanded(child:Text('Premium Experience',style:TextStyle(fontSize:18,fontWeight:FontWeight.w800)))]),
        const SizedBox(height:8),
        const Text('User-based Premium unlocks advanced FRIDAY AI, Ticket Studio, advanced Welcome/Leave embeds, Custom Commands and other premium controls across the communities you manage.',style:TextStyle(color:Colors.white54,height:1.45)),
        const SizedBox(height:12),
        OutlinedButton.icon(onPressed:()=>Navigator.push(c,MaterialPageRoute(builder:(_)=>ProfilePage(api:widget.api,me:widget.me,onLogout:widget.onLogout))),icon:const Icon(Icons.workspace_premium_outlined),label:const Text('View my Premium & profile'))
      ])),
      if(widget.me['owner']==true)...[
        const SizedBox(height:12),
        InkWell(borderRadius:BorderRadius.circular(22),onTap:()=>Navigator.push(c,MaterialPageRoute(builder:(_)=>OwnerAdminPage(api:widget.api))),child:glass(c,Row(children:[
          Container(width:48,height:48,decoration:BoxDecoration(shape:BoxShape.circle,color:gold.withOpacity(.12)),child:const Icon(Icons.admin_panel_settings_rounded,color:gold)),
          const SizedBox(width:14),const Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text('Owner Admin Panel',style:TextStyle(fontSize:17,fontWeight:FontWeight.w800)),SizedBox(height:4),Text('Global notifications and WoodsClub app controls.',style:TextStyle(color:Colors.white54,fontSize:12))])),
          const Icon(Icons.chevron_right_rounded,color:gold)
        ])))
      ],
      const SizedBox(height:18),const Center(child:Text('WOODSCLUB  •  MADE BY HIMANSHU',style:TextStyle(color:Colors.white24,fontSize:10,letterSpacing:1.2)))
    ]);
  }
  Widget statTile(String a,String b,IconData i)=>glass(context,Row(children:[Container(width:42,height:42,decoration:BoxDecoration(shape:BoxShape.circle,color:purple.withOpacity(.16)),child:Icon(i,color:gold,size:20)),const SizedBox(width:10),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(a,style:const TextStyle(color:Colors.white54,fontSize:11)),const SizedBox(height:3),Text(b,style:const TextStyle(fontWeight:FontWeight.w900,fontSize:16))]))]));
  Widget quick(BuildContext c,String label,IconData icon,VoidCallback onTap)=>InkWell(onTap:onTap,borderRadius:BorderRadius.circular(16),child:Container(padding:const EdgeInsets.symmetric(vertical:15,horizontal:8),decoration:BoxDecoration(color:Colors.white.withOpacity(.035),borderRadius:BorderRadius.circular(16),border:Border.all(color:Colors.white10)),child:Column(children:[Icon(icon,color:gold),const SizedBox(height:7),Text(label,style:const TextStyle(fontSize:11,fontWeight:FontWeight.w700))])));

  Widget stat(BuildContext c,String a,String b,IconData i)=>Padding(padding:const EdgeInsets.only(bottom:12),child:glass(c,Row(children:[Container(width:46,height:46,decoration:BoxDecoration(shape:BoxShape.circle,color:purple.withOpacity(.18)),child:Icon(i,color:gold)),const SizedBox(width:14),Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(a,style:const TextStyle(color:Colors.white54,fontSize:12)),Text(b,style:const TextStyle(fontSize:20,fontWeight:FontWeight.w900))])])));
  Widget mini(String a,String b)=>glass(context,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(a,style:const TextStyle(color:Colors.white54,fontSize:12)),const SizedBox(height:5),Text(b,style:const TextStyle(fontWeight:FontWeight.w800))]));
}

Widget woodsClubSystems(BuildContext c){
  const systems=[
    ['Welcome','Beautiful join experiences and Premium Embed Studio.',Icons.waving_hand_outlined],
    ['Moderation','Warnings, timeout, kick, ban and logs.',Icons.shield_outlined],
    ['AutoMod & Security','Anti-spam, links, invites, raid and mention protection.',Icons.security_outlined],
    ['Tickets','Support panels, claims, transcripts and Ticket AI.',Icons.confirmation_number_outlined],
    ['Economy & Shop','Global wallet, bank, inventory and owner-controlled shop.',Icons.account_balance_wallet_outlined],
    ['Levels & Leaderboards','Server XP plus the global WoodsClub progression system.',Icons.emoji_events_outlined],
    ['Community Tools','Suggestions, polls, announcements, giveaways, events and birthdays.',Icons.groups_outlined],
    ['Roles & Commands','Live role management and Premium custom commands.',Icons.admin_panel_settings_outlined],
    ['Analytics & Audit','Activity insights and administrative history.',Icons.analytics_outlined],
    ['FRIDAY AI','Premium server-aware AI control center.',Icons.smart_toy_outlined],
  ];
  return glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
    Row(children:[const Icon(Icons.hub_outlined,color:gold),const SizedBox(width:10),const Expanded(child:Text('WoodsClub Ecosystem',style:TextStyle(fontSize:19,fontWeight:FontWeight.w900)))]),
    const SizedBox(height:6),
    const Text('Everything connected through one premium Discord control center.',style:TextStyle(color:Colors.white54,height:1.35)),
    const SizedBox(height:14),
    for(final x in systems)Padding(
      padding:const EdgeInsets.only(bottom:10),
      child:Container(
        padding:const EdgeInsets.all(13),
        decoration:BoxDecoration(color:Colors.white.withOpacity(.025),borderRadius:BorderRadius.circular(16),border:Border.all(color:Colors.white10)),
        child:Row(children:[
          Container(width:40,height:40,decoration:BoxDecoration(shape:BoxShape.circle,color:purple.withOpacity(.14)),child:Icon(x[2] as IconData,color:gold,size:20)),
          const SizedBox(width:12),
          Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
            Text(x[0] as String,style:const TextStyle(fontWeight:FontWeight.w800)),
            const SizedBox(height:3),Text(x[1] as String,style:const TextStyle(color:Colors.white54,fontSize:12,height:1.3)),
          ])),
        ]),
      ),
    ),
  ]));
}

class ProfilePage extends StatefulWidget{
  final WoodsApi api;
  final Map<String,dynamic> me;
  final VoidCallback onLogout;
  const ProfilePage({super.key,required this.api,required this.me,required this.onLogout});
  @override State<ProfilePage> createState()=>_ProfilePageState();
}

class _ProfilePageState extends State<ProfilePage>{
  bool notifications=true,refreshOnOpen=true,loading=false;
  String localBio='';
  @override void initState(){super.initState();_loadSettings();}
  Future<void> _loadSettings()async{
    final p=await SharedPreferences.getInstance();
    if(!mounted)return;
    setState((){
      notifications=p.getBool('app_notifications')??true;
      refreshOnOpen=p.getBool('refresh_on_open')??true;
      localBio=p.getString('profile_bio')??'';
    });
  }
  Future<void> _saveBool(String key,bool value)async{
    final p=await SharedPreferences.getInstance();
    await p.setBool(key,value);
    if(key=='app_notifications'&&value){
      try{await FirebaseMessaging.instance.requestPermission(alert:true,badge:true,sound:true);}catch(_){}
    }
    if(mounted)setState((){});
  }
  Future<void> _editBio()async{
    final ctl=TextEditingController(text:localBio);
    final value=await showDialog<String>(context:context,builder:(c)=>AlertDialog(
      title:const Text('Edit profile note'),
      content:TextField(controller:ctl,maxLines:4,maxLength:160,decoration:const InputDecoration(hintText:'Tell your WoodsClub community something about you.')),
      actions:[TextButton(onPressed:()=>Navigator.pop(c),child:const Text('Cancel')),FilledButton(onPressed:()=>Navigator.pop(c,ctl.text.trim()),child:const Text('Save'))],
    ));
    ctl.dispose();
    if(value==null)return;
    final p=await SharedPreferences.getInstance();
    await p.setString('profile_bio',value);
    if(mounted)setState(()=>localBio=value);
  }
  Future<void> _logout()async{
    setState(()=>loading=true);
    try{await widget.api.logout();widget.onLogout();}catch(e){
      if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));
    }finally{if(mounted)setState(()=>loading=false);}
  }
  @override Widget build(BuildContext c){
    final u=(widget.me['user']as Map?)??{},e=(widget.me['economy']as Map?)??{},p=(widget.me['progression']as Map?)??{},pr=(widget.me['premium']as Map?)??{};
    final premium=pr['active']==true;
    final name='${u['discord_username']??u['username']??'Woods Member'}';
    return Scaffold(
      appBar:AppBar(title:const Text('My Profile'),actions:[IconButton(onPressed:_loadSettings,icon:const Icon(Icons.refresh_rounded))]),
      body:ListView(padding:const EdgeInsets.fromLTRB(18,8,18,30),children:[
        Container(
          padding:const EdgeInsets.all(22),
          decoration:BoxDecoration(
            borderRadius:BorderRadius.circular(30),
            gradient:const LinearGradient(begin:Alignment.topLeft,end:Alignment.bottomRight,colors:[Color(0xFF21182F),Color(0xFF0D1018),Color(0xFF17111E)]),
            border:Border.all(color:gold.withOpacity(.34)),
            boxShadow:[BoxShadow(color:purple.withOpacity(.16),blurRadius:40,offset:const Offset(0,18))]),
          child:Column(children:[
            ClipRRect(borderRadius:BorderRadius.circular(52),child:u['avatar']!=null?Image.network(u['avatar'],width:104,height:104,fit:BoxFit.cover,errorBuilder:(_,__,___)=>const LogoMark(size:104)):const LogoMark(size:104)),
            const SizedBox(height:15),
            Text(name,style:const TextStyle(fontSize:26,fontWeight:FontWeight.w900),textAlign:TextAlign.center),
            const SizedBox(height:5),
            Text(premium?'✦ Premium WoodsClub Member':'WoodsClub Member',style:TextStyle(color:premium?gold:Colors.white54,fontWeight:FontWeight.w800)),
            const SizedBox(height:14),
            if(localBio.isNotEmpty)Text(localBio,textAlign:TextAlign.center,style:const TextStyle(color:Colors.white60,height:1.4)),
            const SizedBox(height:14),
            OutlinedButton.icon(onPressed:_editBio,icon:const Icon(Icons.edit_outlined),label:const Text('Edit profile note')),
          ])),
        const SizedBox(height:14),
        Row(children:[
          Expanded(child:profileStat('Global Level','${p['level']??1}',Icons.auto_awesome_rounded)),
          const SizedBox(width:10),Expanded(child:profileStat('Global XP','${p['xp']??0}',Icons.bolt_rounded)),
        ]),
        Row(children:[
          Expanded(child:profileStat('Network WC','${e['network']??0}',Icons.account_balance_wallet_outlined)),
          const SizedBox(width:10),Expanded(child:profileStat('Messages','${p['messages']??0}',Icons.chat_bubble_outline_rounded)),
        ]),
        const SizedBox(height:14),
        glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
          const Text('Premium Status',style:TextStyle(fontSize:19,fontWeight:FontWeight.w900)),
          const SizedBox(height:7),
          Text(premium?'Premium is active on your WoodsClub account.':'You are currently on the free WoodsClub experience.',style:const TextStyle(color:Colors.white54,height:1.35)),
          if(pr['expires_at']!=null)...[const SizedBox(height:7),Text('Expires: ${pr['expires_at']}',style:const TextStyle(color:gold,fontSize:12,fontWeight:FontWeight.w700))],
        ])),
        const SizedBox(height:14),
        glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
          const Text('App Settings',style:TextStyle(fontSize:19,fontWeight:FontWeight.w900)),
          const SizedBox(height:5),
          const Text('These settings control this app on your device.',style:TextStyle(color:Colors.white54,fontSize:12)),
          const SizedBox(height:8),
          SwitchListTile(contentPadding:EdgeInsets.zero,value:notifications,onChanged:(v)=>_saveBool('app_notifications',v),title:const Text('Notifications'),subtitle:const Text('Allow WoodsClub push notification permission',style:TextStyle(color:Colors.white54,fontSize:12))),
          SwitchListTile(contentPadding:EdgeInsets.zero,value:refreshOnOpen,onChanged:(v)=>_saveBool('refresh_on_open',v),title:const Text('Refresh data on open'),subtitle:const Text('Keep Home data current when the app opens',style:TextStyle(color:Colors.white54,fontSize:12))),
        ])),
        const SizedBox(height:14),
        glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
          const Text('About WoodsClub',style:TextStyle(fontSize:19,fontWeight:FontWeight.w900)),
          const SizedBox(height:7),
          const Text('WoodsClub is a premium Discord community control center connecting server management, global economy, progression, moderation, security, community tools and FRIDAY AI.',style:TextStyle(color:Colors.white54,height:1.45)),
          const SizedBox(height:10),
          const Text('GLOBAL • AI • ECONOMY',style:TextStyle(color:gold,fontWeight:FontWeight.w900,fontSize:11,letterSpacing:1.4)),
          const SizedBox(height:4),
          const Text('Made by Himanshu',style:TextStyle(color:Colors.white30,fontSize:11)),
        ])),
        const SizedBox(height:18),
        SizedBox(height:52,child:OutlinedButton.icon(onPressed:loading?null:_logout,icon:const Icon(Icons.logout_rounded),label:Text(loading?'Signing out...':'Sign out'))),
      ]),
    );
  }
  Widget profileStat(String a,String b,IconData icon)=>Padding(padding:const EdgeInsets.only(bottom:10),child:glass(context,Row(children:[Container(width:42,height:42,decoration:BoxDecoration(shape:BoxShape.circle,color:purple.withOpacity(.15)),child:Icon(icon,color:gold,size:20)),const SizedBox(width:10),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(a,style:const TextStyle(color:Colors.white54,fontSize:11)),const SizedBox(height:3),Text(b,style:const TextStyle(fontWeight:FontWeight.w900,fontSize:16))]))])));
}

class ServersView extends StatelessWidget{
  final WoodsApi api;final Map<String,dynamic>? servers;const ServersView({super.key,required this.api,required this.servers});
  @override Widget build(BuildContext c){final list=(servers?['servers']as List?)?.cast<Map<String,dynamic>>()??[];return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
    const Text('Your Servers',style:TextStyle(fontSize:30,fontWeight:FontWeight.w900)),const SizedBox(height:7),const Text('Servers where you can manage WoodsClub.',style:TextStyle(color:Colors.white54)),const SizedBox(height:18),
    if(list.isEmpty)glass(c,const Padding(padding:EdgeInsets.all(24),child:Text('No manageable WoodsClub servers were found.',style:TextStyle(color:Colors.white54)))),
    for(final s in list)Padding(padding:const EdgeInsets.only(bottom:12),child:ServerCard(api:api,server:s))
  ]);}
}
class ServerCard extends StatelessWidget{
  final WoodsApi api;final Map<String,dynamic> server;const ServerCard({super.key,required this.api,required this.server});
  @override Widget build(BuildContext c)=>InkWell(borderRadius:BorderRadius.circular(24),onTap:()=>Navigator.push(c,MaterialPageRoute(builder:(_)=>ServerPage(api:api,server:server))),child:glass(c,Row(children:[
    ClipRRect(borderRadius:BorderRadius.circular(16),child:server['icon']!=null?Image.network(server['icon'],width:58,height:58,fit:BoxFit.cover,errorBuilder:(_,__,___)=>const LogoMark(size:58)):const LogoMark(size:58)),
    const SizedBox(width:15),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(server['name']??'Server',style:const TextStyle(fontSize:18,fontWeight:FontWeight.w800)),const SizedBox(height:4),Text('${server['member_count']??0} members • ${(server['owner']==true)?'Owner':'Manager'}',style:const TextStyle(color:Colors.white54))])),const Icon(Icons.chevron_right_rounded,color:gold)
  ])));
}

const modules=[
  ['welcome','👋','Welcome','Configure join messages and Premium Embed Studio.'],
  ['leave','🚪','Leave','Configure departure messages and embeds.'],
  ['moderation','🛡️','Moderation','Logs and warning workflow settings.'],
  ['automod','🤖','AutoMod','Spam and link protection.'],
  ['security','🔐','Security','Raid, invite and mention protection.'],
  ['tickets','🎫','Tickets','Ticket panel and support configuration.'],
  ['suggestions','💡','Suggestions','Suggestion channel and review records.'],
  ['polls','📊','Polls','Poll channel configuration.'],
  ['announcements','📢','Announcements','Announcement channel configuration.'],
  ['levels','⭐','Levels & XP','Server progression configuration.'],
  ['roles','🎭','Roles','Live Discord role inventory.'],
  ['giveaways','🎁','Giveaways','Giveaway records and status.'],
  ['custom-commands','⚡','Custom Commands','Website-managed command records.'],
  ['events','📅','Events','Community event records.'],
  ['birthdays','🎂','Birthdays','Birthday records.'],
  ['leaderboard','🏆','Leaderboard','Server XP leaderboard.'],
  ['analytics','📈','Analytics','Activity insights.'],
  ['audit','📜','Audit Log','Administrative history.'],
  ['ai','🤖','FRIDAY AI','Premium AI control center.'],
  ['general','⚙️','General','Public server page settings.'],
];

class ServerPage extends StatefulWidget{final WoodsApi api;final Map<String,dynamic> server;const ServerPage({super.key,required this.api,required this.server});@override State<ServerPage> createState()=>_ServerState();}
class _ServerState extends State<ServerPage>{
  Map<String,dynamic>? info;bool loading=true;
  @override void initState(){super.initState();load();}
  Future<void> load()async{try{info=await widget.api.server(int.parse(widget.server['key'].toString()));}catch(e){}if(mounted)setState(()=>loading=false);}
  @override Widget build(BuildContext c){final s=(info?['server']as Map?)??widget.server;final stats=(info?['stats']as Map?)??{};
    return Scaffold(appBar:AppBar(title:Text(s['name']??'Server')),body:ListView(padding:const EdgeInsets.fromLTRB(18,8,18,30),children:[
      if(loading)const Padding(padding:EdgeInsets.only(bottom:10),child:LinearProgressIndicator(minHeight:2)),
      glass(c,Row(children:[ClipRRect(borderRadius:BorderRadius.circular(15),child:s['icon']!=null?Image.network(s['icon'],width:58,height:58):const LogoMark(size:58)),const SizedBox(width:14),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(s['name']??'',style:const TextStyle(fontSize:22,fontWeight:FontWeight.w900)),Text('${stats['members']??s['member_count']??0} members • ${stats['open_tickets']??0} open tickets',style:const TextStyle(color:Colors.white54))]))])), 
      const SizedBox(height:18),const Text('Control Center',style:TextStyle(fontSize:26,fontWeight:FontWeight.w900)),const SizedBox(height:10),
      for(final m in modules)Padding(padding:const EdgeInsets.only(bottom:10),child:InkWell(borderRadius:BorderRadius.circular(20),onTap:()=>Navigator.push(c,MaterialPageRoute(builder:(_)=>FeaturePage(api:widget.api,guildId:int.parse(widget.server['key'].toString()),module:m,serverInfo:info??{}))),child:glass(c,Row(children:[Text(m[1],style:const TextStyle(fontSize:25)),const SizedBox(width:14),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(m[2],style:const TextStyle(fontWeight:FontWeight.w800,fontSize:16)),Text(m[3],style:const TextStyle(color:Colors.white54,fontSize:12))])),const Icon(Icons.chevron_right_rounded,color:gold)]))))
    ]));}
}

class FeaturePage extends StatefulWidget{
  final WoodsApi api;final int guildId;final List<String> module;final Map<String,dynamic> serverInfo;
  const FeaturePage({super.key,required this.api,required this.guildId,required this.module,required this.serverInfo});
  @override State<FeaturePage> createState()=>_FeatureState();
}
class _FeatureState extends State<FeaturePage>{
  Map<String,dynamic>? data;bool loading=true,saving=false;String? loadError;final Map<String,TextEditingController> ctl={};final Map<String,bool> checks={};
  String? selectedChannel;
  @override void initState(){super.initState();load();}
  String key(String k)=>k;
  Future<void> load()async{
    try{
      data=await widget.api.feature(widget.guildId,widget.module[0]);
      loadError=null;
      final c=(data?['config']as Map?)?.cast<String,dynamic>()??{};
      final embed=(c['embed']as Map?)?.cast<String,dynamic>()??{};
      for(final k in ['message','title','description','color','footer','thumbnail','log_channel','security_level','verification_level','xp_per_message','mention_limit','category','header','button_text','custom_instructions','history_limit','personality']){
        final v=c[k]??embed[k];
        if(v!=null){ctl[k]?.dispose();ctl[k]=TextEditingController(text:v.toString());}
      }
      for(final k in ['enabled','warn_dm','anti_spam','anti_links','raid_protection','invite_filter','public_page','dropdown_enabled','ai_enabled','claim_enabled','mention_only'])checks[k]=c[k]==true;
      final chat=(c['chat']as Map?)?.cast<String,dynamic>()??{};
      if(widget.module[0]=='ai'){
        checks['enabled']=(c['enabled']??chat['enabled'])==true;
        checks['mention_only']=(c['mention_only']??chat['mention_only'])==true;
        for(final k in ['personality','custom_instructions','history_limit']){
          final v=c[k]??chat[k];
          if(v!=null){ctl[k]?.dispose();ctl[k]=TextEditingController(text:v.toString());}
        }
        selectedChannel=(c['channel_id']??chat['channel_id']??'').toString();
      }else{
        selectedChannel=(c['channel']??c['panel_channel']??'').toString();
      }
    }catch(e){loadError=e.toString();}
    if(mounted)setState(()=>loading=false);
  }
  @override void dispose(){for(final x in ctl.values)x.dispose();super.dispose();}
  Future<void> save()async{
    setState(()=>saving=true);final f=widget.module[0];final p=<String,dynamic>{};
    if(f=='welcome'||f=='leave'){p['enabled']=checks['enabled']==true;p['channel']=selectedChannel??'';p['message']=ctl['message']?.text??'';if((data?['premium']??false)==true)p['embed']={'title':ctl['title']?.text??'','description':ctl['description']?.text??'','color':ctl['color']?.text??'#8b5cf6','footer':ctl['footer']?.text??'','thumbnail':ctl['thumbnail']?.text??''};}
    else if(f=='moderation'){p['log_channel']=ctl['log_channel']?.text??'';p['warn_dm']=checks['warn_dm']==true;}
    else if(f=='automod'){p.addAll({'enabled':checks['enabled']==true,'anti_spam':checks['anti_spam']==true,'anti_links':checks['anti_links']==true});}
    else if(f=='security'){p.addAll({'security_level':ctl['security_level']?.text??'standard','verification_level':ctl['verification_level']?.text??'standard','raid_protection':checks['raid_protection']==true,'invite_filter':checks['invite_filter']==true,'mention_limit':int.tryParse(ctl['mention_limit']?.text??'5')??5});}
    else if(['suggestions','polls','announcements'].contains(f)){p['channel']=selectedChannel??'';}
    else if(f=='levels'){p.addAll({'enabled':checks['enabled']==true,'xp_per_message':int.tryParse(ctl['xp_per_message']?.text??'10')??10});}
    else if(f=='general'){p['public_page']=checks['public_page']==true;}
    else if(f=='tickets'){
      p.addAll({'enabled':checks['enabled']==true,'title':ctl['title']?.text??'Support Ticket','description':ctl['description']?.text??'','category':ctl['category']?.text??'','dropdown_enabled':checks['dropdown_enabled']==true,'panel_channel':selectedChannel});
      if(data?['premium']==true)p.addAll({'header':ctl['header']?.text??'','color':ctl['color']?.text??'#8b5cf6','button_text':ctl['button_text']?.text??'Create Ticket','footer':ctl['footer']?.text??'','ai_enabled':checks['ai_enabled']==true,'claim_enabled':checks['claim_enabled']==true});
    }
    else if(f=='ai'){p['enabled']=checks['enabled']==true;p['chat']={'enabled':checks['enabled']==true,'channel_id':selectedChannel,'personality':ctl['personality']?.text??'friendly','custom_instructions':ctl['custom_instructions']?.text??'','mention_only':checks['mention_only']==true,'history_limit':int.tryParse(ctl['history_limit']?.text??'8')??8};}
    try{await widget.api.saveFeature(widget.guildId,f,p);if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Saved to WoodsClub database.')));}catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}finally{if(mounted)setState(()=>saving=false);}
  }
  Widget field(String k,String label,{int max=1}){ctl[k]??=TextEditingController();return Padding(padding:const EdgeInsets.only(bottom:12),child:TextField(controller:ctl[k],maxLines:max,decoration:InputDecoration(labelText:label)));}
  Widget toggle(String k,String label)=>SwitchListTile(contentPadding:EdgeInsets.zero,value:checks[k]==true,onChanged:(v)=>setState(()=>checks[k]=v),title:Text(label));
  Widget selectChannel(String label){final ch=((widget.serverInfo['channels']as List?)??[]).where((x)=>x['type']==0||x['type']==5).toList();return DropdownButtonFormField<String>(value:selectedChannel==''?null:selectedChannel,decoration:InputDecoration(labelText:label),items:[const DropdownMenuItem(value:'',child:Text('No channel')),...ch.map((x)=>DropdownMenuItem(value:x['key'].toString(),child:Text('# ${x['name']}')))],onChanged:(v)=>setState(()=>selectedChannel=v??''));}
  @override Widget build(BuildContext c){if(loading)return const Scaffold(body:Center(child:CircularProgressIndicator()));final f=widget.module[0];final premium=data?['premium']==true;final config=(data?['config']as Map?)??{};return Scaffold(appBar:AppBar(title:Text(widget.module[2],style:const TextStyle(fontWeight:FontWeight.w800)),actions:[IconButton(onPressed:load,icon:const Icon(Icons.refresh_rounded))]),body:Container(decoration:const BoxDecoration(gradient:LinearGradient(begin:Alignment.topCenter,end:Alignment.bottomCenter,colors:[Color(0xFF0A0A12),bg])),child:ListView(padding:const EdgeInsets.fromLTRB(16,12,16,40),children:[
    if(['roles','custom-commands','giveaways','events','birthdays','suggestions','polls','tickets','analytics','audit','leaderboard'].contains(f))
      ManagementFeature(api:widget.api,guildId:widget.guildId,module:f,data:data,serverInfo:widget.serverInfo),
    if(loadError!=null)Padding(padding:const EdgeInsets.only(bottom:14),child:glass(c,Column(children:[const Icon(Icons.cloud_off_rounded,color:Colors.redAccent,size:30),const SizedBox(height:8),const Text('Could not load this feature',style:TextStyle(fontWeight:FontWeight.w800)),const SizedBox(height:5),Text(loadError!,textAlign:TextAlign.center,style:const TextStyle(color:Colors.white54,fontSize:12)),const SizedBox(height:10),FilledButton.icon(onPressed:load,icon:const Icon(Icons.refresh),label:const Text('Try again'))]))),if(f=='welcome')...[
      toggle('enabled','Enable welcome system'),selectChannel('Welcome channel'),field('message','Welcome message',max:4),const Text('Placeholders: {mention} • {user} • {server} • {server_join_date}',style:TextStyle(color:Colors.white54)),
      if(premium) ...[const SizedBox(height:15),const Text('Premium Embed Studio',style:TextStyle(color:gold,fontSize:18,fontWeight:FontWeight.w800)),field('title','Embed title'),field('description','Embed description',max:4),field('color','Accent color'),field('footer','Footer'),field('thumbnail','Thumbnail URL')]
    ],
    if(f=='leave')...[
      toggle('enabled','Enable leave system'),selectChannel('Leave channel'),field('message','Leave message',max:4),
      if(premium)...[const SizedBox(height:15),const Text('Premium Embed Studio',style:TextStyle(color:gold,fontSize:18,fontWeight:FontWeight.w800)),field('title','Embed title'),field('description','Embed description',max:4),field('color','Accent color'),field('footer','Footer')]
    ],
    if(f=='moderation')... [field('log_channel','Moderation log channel ID'),toggle('warn_dm','DM users when warned')],
    if(f=='automod')... [toggle('enabled','Enable AutoMod'),toggle('anti_spam','Anti-spam'),toggle('anti_links','Anti-link protection')],
    if(f=='security')... [field('security_level','Security level (standard/strict)'),field('verification_level','Verification level'),toggle('raid_protection','Raid protection'),toggle('invite_filter','Invite filter'),field('mention_limit','Mention limit')],
    if(['suggestions','polls','announcements'].contains(f))...[selectChannel('Channel')],
    if(f=='levels')...[toggle('enabled','Enable XP tracking'),field('xp_per_message','XP per message')],
    if(f=='general')...[toggle('public_page','Show public server page')],
    if(f=='tickets')...[
      toggle('enabled','Enable ticket system'),field('title','Ticket panel title'),field('description','Ticket panel message',max:5),selectChannel('Fallback panel channel'),field('category','Ticket category ID'),toggle('dropdown_enabled','Enable ticket dropdown'),
      if(premium)...[const SizedBox(height:10),const Text('Premium Ticket Studio',style:TextStyle(color:gold,fontSize:18,fontWeight:FontWeight.w800)),field('header','Header'),field('color','Embed colour'),field('button_text','Create button text'),field('footer','Footer'),toggle('ai_enabled','Ticket AI Helper'),toggle('claim_enabled','Claim / Unclaim')]
    ],
    if(f=='ai')...[
      if(!premium)glass(c,const Text('FRIDAY AI requires WoodsClub Premium.',style:TextStyle(color:gold,fontWeight:FontWeight.w700))) else ...[
        toggle('enabled','Enable FRIDAY AI'),selectChannel('AI chat channel'),field('personality','Personality'),field('custom_instructions','Custom instructions',max:5),field('history_limit','Conversation memory (1-8)'),toggle('mention_only','Mention only')
      ]
    ],
    if(!['roles','custom-commands','giveaways','events','birthdays','analytics','audit','leaderboard'].contains(f))...[
      const SizedBox(height:18),SizedBox(height:54,child:FilledButton(onPressed:saving?null:save,child:saving?const CircularProgressIndicator():const Text('Save changes',style:TextStyle(fontWeight:FontWeight.w800))))
    ]
  ])));}
}

class ManagementFeature extends StatefulWidget{
  final WoodsApi api; final int guildId; final String module; final Map<String,dynamic>? data; final Map<String,dynamic> serverInfo;
  const ManagementFeature({super.key,required this.api,required this.guildId,required this.module,this.data,required this.serverInfo});
  @override State<ManagementFeature> createState()=>_ManagementState();
}
class _ManagementState extends State<ManagementFeature>{
  bool busy=false; Map<String,dynamic>? data;
  @override void initState(){super.initState();data=widget.data;refresh();}
  Future<void> refresh()async{try{data=await widget.api.feature(widget.guildId,widget.module);}catch(_){}if(mounted)setState((){});}
  Future<void> run(Map<String,dynamic> body)async{
    setState(()=>busy=true);
    try{await widget.api.action(widget.guildId,body);await refresh();if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('WoodsClub updated successfully.')));}
    catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>busy=false);}
  }
  Future<String?> ask(String title,String label,{String initial=''})async{
    final ctl=TextEditingController(text:initial);
    final value=await showDialog<String>(context:context,builder:(c)=>AlertDialog(
      title:Text(title),content:TextField(controller:ctl,autofocus:true,maxLines:4,decoration:InputDecoration(labelText:label)),
      actions:[TextButton(onPressed:()=>Navigator.pop(c),child:const Text('Cancel')),FilledButton(onPressed:()=>Navigator.pop(c,ctl.text.trim()),child:const Text('Save'))]));
    ctl.dispose();return value;
  }
  Future<void> roleCreate()async{final name=await ask('Create role','Role name');if(name==null||name.isEmpty)return;await run({'action':'role_create','name':name});}
  Future<void> customCreate()async{final trigger=await ask('Custom command','Trigger (without !)');if(trigger==null||trigger.isEmpty)return;final response=await ask('Custom command response','Response');if(response==null||response.isEmpty)return;await run({'action':'custom_command_save','trigger':trigger,'response':response});}
  Future<void> customEdit(Map<String,dynamic> x)async{
    final trigger=await ask('Edit custom command','Trigger (without !)',initial:'${x['trigger']??''}');if(trigger==null||trigger.isEmpty)return;
    final response=await ask('Edit response','Response',initial:'${x['response']??''}');if(response==null||response.isEmpty)return;
    await run({'action':'custom_command_save','id':x['id'],'trigger':trigger,'response':response,'enabled':x['enabled']==true});
  }
  Future<void> eventCreate()async{final title=await ask('Create event','Event title');if(title==null||title.isEmpty)return;final minutes=await ask('Event timing','Minutes from now');if(minutes==null)return;await run({'action':'event_create','title':title,'minutes':int.tryParse(minutes)??0});}
  Future<void> birthdayCreate()async{final user=await ask('Birthday member','Discord user ID');if(user==null||user.isEmpty)return;final date=await ask('Birthday','Month/Day, e.g. 12/31');if(date==null)return;final p=date.split('/');if(p.length!=2)return;await run({'action':'birthday_save','user_id':user,'month':int.tryParse(p[0])??0,'day':int.tryParse(p[1])??0});}
  Future<void> giveawayCreate()async{final prize=await ask('Giveaway prize','Prize');if(prize==null||prize.isEmpty)return;final minutes=await ask('Giveaway duration','Minutes');if(minutes==null)return;final winners=await ask('Winner count','Number of winners',initial:'1');if(winners==null)return;final channels=((widget.serverInfo['channels']as List?)??[]).where((x)=>x['type']==0).toList();if(channels.isEmpty)return;await run({'action':'giveaway_create','prize':prize,'minutes':int.tryParse(minutes)??0,'winners':int.tryParse(winners)??1,'channel_id':channels.first['key'].toString()});}
  Future<void> pollCreate()async{final q=await ask('Poll question','Question');if(q==null||q.isEmpty)return;final raw=await ask('Poll options','Separate options with |');if(raw==null)return;final options=raw.split('|').map((x)=>x.trim()).where((x)=>x.isNotEmpty).toList();final channels=((widget.serverInfo['channels']as List?)??[]).where((x)=>x['type']==0).toList();if(options.length<2||channels.isEmpty)return;await run({'action':'poll_create','question':q,'options':options,'channel_id':channels.first['key'].toString()});}
  Future<void> roleAssign()async{
    final user=await ask('Assign role','Discord user ID');if(user==null||user.isEmpty)return;
    final role=await ask('Role ID','Discord role ID');if(role==null||role.isEmpty)return;
    await run({'action':'role_assign','user_id':user,'role_id':role});
  }
  Future<void> roleEdit(Map<String,dynamic> x)async{
    final name=await ask('Edit role','Role name',initial:(x['name']??'').toString());if(name==null||name.isEmpty)return;
    await run({'action':'role_edit','role_id':x['key'],'name':name});
  }
  Future<void> customToggle(Map<String,dynamic> x)async=>run({'action':'custom_command_toggle','id':x['id'],'enabled':x['enabled']!=true});
  Future<void> customDelete(Map<String,dynamic> x)async=>run({'action':'custom_command_delete','id':x['id']});
  Future<void> roleDelete(Map<String,dynamic> x)async=>run({'action':'role_delete','role_id':x['key']});
  @override Widget build(BuildContext c){
    final f=widget.module;final records=(data?['records']as List?)?.cast<Map<String,dynamic>>()??[];final lb=(data?['leaderboard']as List?)?.cast<Map<String,dynamic>>()??[];
    final title={'roles':'Roles','custom-commands':'Custom Commands','giveaways':'Giveaways','events':'Events','birthdays':'Birthdays','suggestions':'Suggestions','polls':'Polls','tickets':'Tickets','analytics':'Analytics','audit':'Audit Log','leaderboard':'Server Leaderboard'}[f]??'Management';
    return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
      Row(children:[Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(title,style:const TextStyle(fontSize:30,fontWeight:FontWeight.w900)),const SizedBox(height:5),Text(_subtitle(f),style:const TextStyle(color:Colors.white54))])),IconButton(onPressed:busy?null:refresh,icon:const Icon(Icons.refresh_rounded,color:gold))]),
      const SizedBox(height:14),
      if(f=='roles')...[
        SizedBox(width:double.infinity,child:FilledButton.icon(onPressed:busy?null:roleCreate,icon:const Icon(Icons.add),label:const Text('Create role'))),
        const SizedBox(height:8),SizedBox(width:double.infinity,child:OutlinedButton.icon(onPressed:busy?null:roleAssign,icon:const Icon(Icons.person_add_alt_1),label:const Text('Assign role to member'))),
        const SizedBox(height:12),for(final x in records)_record(c,x['name']??'Role','Position ${x['position']??0} • ${x['managed']==true?'Managed':'Editable'}',x['key'],action:x['managed']==true?null:()=>roleEdit(x),button:'Edit',secondary:x['managed']==true?null:()=>roleDelete(x),secondaryButton:'Delete'),
      ] else if(f=='custom-commands')...[
        SizedBox(width:double.infinity,child:FilledButton.icon(onPressed:busy?null:customCreate,icon:const Icon(Icons.add),label:const Text('Create custom command'))),
        const SizedBox(height:12),for(final x in records)_record(c,'!${x['trigger']??''}','${x['response']??''} • ${x['enabled']==true?'Enabled':'Disabled'}',x['id'],action:()=>customEdit(x),button:'Edit',secondary:()=>customDelete(x),secondaryButton:'Delete'),
      ] else if(f=='giveaways')...[
        SizedBox(width:double.infinity,child:FilledButton.icon(onPressed:busy?null:giveawayCreate,icon:const Icon(Icons.card_giftcard),label:const Text('Create giveaway'))),
        const SizedBox(height:12),for(final x in records)_record(c,x['prize']??'Giveaway','${x['status']??''} • ${x['winners']??1} winner(s)',x['id'],action:x['status']=='running'?()=>run({'action':'giveaway_end','id':x['id']}):x['status']=='ended'?()=>run({'action':'giveaway_reroll','id':x['id']}):null,button:x['status']=='running'?'End':'Reroll'),
      ] else if(f=='events')...[
        SizedBox(width:double.infinity,child:FilledButton.icon(onPressed:busy?null:eventCreate,icon:const Icon(Icons.add),label:const Text('Schedule event'))),
        const SizedBox(height:12),for(final x in records)_record(c,x['title']??'Event',x['description']??'',x['id'],action:()=>run({'action':'event_delete','id':x['id']}),button:'Delete'),
      ] else if(f=='birthdays')...[
        SizedBox(width:double.infinity,child:FilledButton.icon(onPressed:busy?null:birthdayCreate,icon:const Icon(Icons.cake_outlined),label:const Text('Add birthday'))),
        const SizedBox(height:12),for(final x in records)_record(c,'User ${x['user_id']??''}','${x['month']??0}/${x['day']??0}',x['user_id'],action:()=>run({'action':'birthday_delete','user_id':x['user_id']}),button:'Delete'),
      ] else if(f=='suggestions')...[
        for(final x in records)_record(c,'Suggestion #${x['id']??''}',x['content']??'','${x['id']??''}',action:()=>run({'action':'suggestion_status','id':x['id'],'status':x['status']=='approved'?'rejected':'approved'}),button:x['status']=='approved'?'Reject':'Approve'),
      ] else if(f=='polls')...[
        SizedBox(width:double.infinity,child:FilledButton.icon(onPressed:busy?null:pollCreate,icon:const Icon(Icons.add_chart),label:const Text('Create poll'))),
        const SizedBox(height:12),for(final x in records)_record(c,x['question']??'Poll','${x['options']??[]} • ${x['active']==true?'Active':'Closed'}',x['id'],action:()=>run({'action':'poll_toggle','id':x['id'],'active':x['active']!=true}),button:x['active']==true?'Close':'Reopen'),
      ] else if(f=='tickets')...[
        for(final x in records)_record(c,'Ticket #${x['id']??''}','${x['status']??''} • User ${x['user_id']??''}',x['id'],action:x['status']=='open'?()=>run({'action':'ticket_close','id':x['id']}):null,button:'Close'),
      ] else if(f=='leaderboard')...[
        for(final x in lb)_leader(c,x),
      ] else if(f=='analytics')...[
        _analytics(c,records),const SizedBox(height:12),for(final x in records.take(50))_record(c,x['event']??'Event','${x['created_at']??''} • User ${x['user_id']??''}',null),
      ] else if(f=='audit')...[
        for(final x in records)_record(c,x['action']??'Action','${x['details']??''}\\n${x['created_at']??''}',null),
      ],
      if(busy)const Padding(padding:EdgeInsets.all(18),child:Center(child:CircularProgressIndicator())),
    ]);
  }
  String _subtitle(String f)=>const {'roles':'Manage live Discord roles and server members.','custom-commands':'Create, edit and control Premium custom commands.','giveaways':'Create and end interactive community giveaways.','events':'Schedule and remove community events.','birthdays':'Maintain server birthday records.','suggestions':'Review and approve or reject community suggestions.','polls':'Create and close community polls.','tickets':'Monitor and close support tickets.','analytics':'Review WoodsClub activity and usage events.','audit':'Review administrative actions.','leaderboard':'XP, levels and messages ordered from highest to lowest.'}[f]??'Manage WoodsClub from your phone.';
  Widget _record(BuildContext c,String title,String sub,dynamic id,{VoidCallback? action,String button='Manage',VoidCallback? secondary,String secondaryButton='More'})=>Padding(padding:const EdgeInsets.only(bottom:10),child:glass(c,Row(children:[Container(width:44,height:44,decoration:BoxDecoration(shape:BoxShape.circle,color:purple.withOpacity(.18)),child:Center(child:Text(id?.toString()??'•',style:const TextStyle(color:gold,fontWeight:FontWeight.w900,fontSize:11)))),const SizedBox(width:12),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(title,style:const TextStyle(fontWeight:FontWeight.w800)),const SizedBox(height:4),Text(sub,style:const TextStyle(color:Colors.white54,fontSize:12,height:1.3),maxLines:4,overflow:TextOverflow.ellipsis)])),if(action!=null)TextButton(onPressed:busy?null:action,child:Text(button)),if(secondary!=null)TextButton(onPressed:busy?null:secondary,child:Text(secondaryButton,style:const TextStyle(color:Colors.redAccent))) ])));
  Widget _leader(BuildContext c,Map<String,dynamic> x)=>Padding(padding:const EdgeInsets.only(bottom:10),child:glass(c,Row(children:[SizedBox(width:38,child:Text('#${x['rank']}',style:const TextStyle(color:gold,fontWeight:FontWeight.w900))),ClipRRect(borderRadius:BorderRadius.circular(22),child:x['avatar']!=null?Image.network(x['avatar'],width:44,height:44,fit:BoxFit.cover):const LogoMark(size:44)),const SizedBox(width:12),Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(x['username']??'Unknown User',style:const TextStyle(fontWeight:FontWeight.w800)),Text('Level ${x['level']??0} • ${x['xp']??0} XP • ${x['messages']??0} messages',style:const TextStyle(color:Colors.white54,fontSize:12))]))])));
  Widget _analytics(BuildContext c,List<Map<String,dynamic>> rows){final counts=<String,int>{};for(final x in rows){final k=(x['event']??'unknown').toString();counts[k]=(counts[k]??0)+1;}return glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[const Text('Activity overview',style:TextStyle(fontSize:19,fontWeight:FontWeight.w800)),const SizedBox(height:10),Text('Total tracked events: ${rows.length}',style:const TextStyle(color:Colors.white54)),const SizedBox(height:8),for(final e in counts.entries.take(10))Padding(padding:const EdgeInsets.only(bottom:6),child:Row(children:[Expanded(child:Text(e.key)),Text('${e.value}',style:const TextStyle(color:gold,fontWeight:FontWeight.w800))]))]));}
}
class RecordFeature extends StatelessWidget{
  final Map<String,dynamic>? data;const RecordFeature({super.key,this.data});
  @override Widget build(BuildContext c){final list=(data?['records']as List?)?.cast<Map<String,dynamic>>()??[];final lb=(data?['leaderboard']as List?)?.cast<Map<String,dynamic>>()??[];final roles=(data?['roles']as List?)?.cast<Map<String,dynamic>>()??[];return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
    Text(lb.isNotEmpty?'Server Leaderboard':roles.isNotEmpty?'Server Roles':'Records',style:const TextStyle(fontSize:28,fontWeight:FontWeight.w900)),const SizedBox(height:12),
    if(list.isEmpty&&lb.isEmpty&&roles.isEmpty)glass(c,const Padding(padding:EdgeInsets.all(24),child:Text('No records yet.',style:TextStyle(color:Colors.white54)))),
    for(final x in lb)recordRow(c,x['rank'],'${x['username']??'Unknown User'}','Level ${x['level']??0} • ${x['xp']??0} XP',x['avatar']),
    for(final x in roles)recordRow(c,null,x['name']??'Role','Position ${x['position']??0}',null),
    for(final x in list)recordRow(c,null,(x['title']??x['trigger']??x['prize']??x['action']??'Record').toString(),(x['description']??x['response']??x['status']??x['details']??'').toString(),null)
  ]);}
  Widget recordRow(BuildContext c,dynamic rank,String title,String sub,String? avatar){
    return Padding(
      padding:const EdgeInsets.only(bottom:10),
      child:glass(c,Row(children:[
        if(avatar!=null)
          ClipRRect(borderRadius:BorderRadius.circular(25),child:Image.network(avatar,width:42,height:42,fit:BoxFit.cover))
        else
          Container(width:42,height:42,decoration:BoxDecoration(shape:BoxShape.circle,color:purple.withOpacity(.18)),child:Center(child:Text(rank?.toString()??'•',style:const TextStyle(color:gold,fontWeight:FontWeight.w900)))),
        const SizedBox(width:12),
        Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
          Text(title,style:const TextStyle(fontWeight:FontWeight.w800)),
          Text(sub,style:const TextStyle(color:Colors.white54,fontSize:12))
        ]))
      ]))
    );
  }
}
class LeaderboardView extends StatelessWidget{final Map<String,dynamic>? data;const LeaderboardView({super.key,this.data});@override Widget build(BuildContext c){
  final list=((data?['leaderboard']as List?)??[]).cast<Map<String,dynamic>>().toList();
  // Re-sort on-device as a final guard so an older backend response can never
  // make the richest player appear below a poorer player.
  list.sort((a,b){
    final an=int.tryParse('${a['network']??0}')??0;
    final bn=int.tryParse('${b['network']??0}')??0;
    if(bn!=an)return bn.compareTo(an);
    final au=(a['username']??'').toString().toLowerCase();
    final bu=(b['username']??'').toString().toLowerCase();
    return au.compareTo(bu);
  });
  return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
    const Text('Global Leaderboard',style:TextStyle(fontSize:30,fontWeight:FontWeight.w900)),
    const SizedBox(height:7),const Text('Ranked by Network — Wallet + Bank.',style:TextStyle(color:Colors.white54)),
    const SizedBox(height:18),
    for(int i=0;i<list.length;i++)
      Padding(padding:const EdgeInsets.only(bottom:10),child:glass(c,Row(children:[
        SizedBox(width:42,child:Text('#${i+1}',style:const TextStyle(color:gold,fontWeight:FontWeight.w900))),
        ClipRRect(borderRadius:BorderRadius.circular(22),child:list[i]['avatar']!=null?Image.network(list[i]['avatar'],width:44,height:44,fit:BoxFit.cover):const LogoMark(size:44)),
        const SizedBox(width:12),
        Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
          Text(list[i]['username']??'Unknown User',style:const TextStyle(fontWeight:FontWeight.w800)),
          Text('Wallet ${list[i]['wallet']??0} • Bank ${list[i]['bank']??0}',style:const TextStyle(color:Colors.white54,fontSize:12))
        ])),
        Text('${list[i]['network']??0} WC',style:const TextStyle(color:gold,fontWeight:FontWeight.w900))
      ])))
  ]);
}}

class EconomyView extends StatefulWidget{
  final WoodsApi api;final Map<String,dynamic> me;
  const EconomyView({super.key,required this.api,required this.me});
  @override State<EconomyView> createState()=>_EconomyState();
}
class _EconomyState extends State<EconomyView>{
  Map<String,dynamic>? bank,shop,inventory;bool busy=false;
  @override void initState(){super.initState();load();}
  Future<void> load()async{
    final results=await Future.wait<Map<String,dynamic>?>([
      widget.api.bankHistory().then<Map<String,dynamic>?>((v)=>v).catchError((_)=>null),
      widget.api.shop().then<Map<String,dynamic>?>((v)=>v).catchError((_)=>null),
      widget.api.inventory().then<Map<String,dynamic>?>((v)=>v).catchError((_)=>null),
    ]);
    if(!mounted)return;
    setState((){if(results[0]!=null)bank=results[0];if(results[1]!=null)shop=results[1];if(results[2]!=null)inventory=results[2];});
  }
  Future<void> amountAction(String action)async{
    final ctl=TextEditingController();
    final v=await showDialog<String>(context:context,builder:(c)=>AlertDialog(title:Text(action=='deposit'?'Deposit WC':'Withdraw WC'),content:TextField(controller:ctl,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Amount')),actions:[TextButton(onPressed:()=>Navigator.pop(c),child:const Text('Cancel')),FilledButton(onPressed:()=>Navigator.pop(c,ctl.text),child:const Text('Continue'))]));
    ctl.dispose();if(v==null)return;setState(()=>busy=true);
    try{await widget.api.economyAction({'action':action,'amount':int.tryParse(v)??0});await load();if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Economy updated successfully.')));}
    catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>busy=false);}
  }
  Future<void> buy(Map<String,dynamic> item)async{
    setState(()=>busy=true);
    try{await widget.api.economyAction({'action':'buy','item_id':item['id'],'quantity':1});await load();if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text('${item['name']} purchased.')));}
    catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>busy=false);}
  }
  @override Widget build(BuildContext c){
    final e=(widget.me['economy']as Map?)??{};final items=((shop?['items']as List?)??[]);final inv=((inventory?['items']as List?)??[]);
    return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
      const Text('Economy',style:TextStyle(fontSize:30,fontWeight:FontWeight.w900)),const SizedBox(height:6),
      const Text('Manage your global WC wallet, bank, inventory and shop.',style:TextStyle(color:Colors.white54)),const SizedBox(height:16),
      Row(children:[Expanded(child:mini('Wallet','${e['wallet']??0} WC')),const SizedBox(width:10),Expanded(child:mini('Bank','${e['bank']??0} WC'))]),
      mini('Network','${e['network']??0} WC'),
      Row(children:[Expanded(child:FilledButton.icon(onPressed:busy?null:()=>amountAction('deposit'),icon:const Icon(Icons.savings_outlined),label:const Text('Deposit'))),const SizedBox(width:10),Expanded(child:OutlinedButton.icon(onPressed:busy?null:()=>amountAction('withdraw'),icon:const Icon(Icons.account_balance_wallet_outlined),label:const Text('Withdraw')))]),
      const SizedBox(height:12),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[const Text('Bank History',style:TextStyle(fontSize:18,fontWeight:FontWeight.w800)),const SizedBox(height:10),for(final x in ((bank?['history']as List?)??[]).take(10))Padding(padding:const EdgeInsets.only(bottom:7),child:Text('${x['type']} • ${x['amount']} WC • balance ${x['balance_after']}',style:const TextStyle(color:Colors.white60,fontSize:12))),if(((bank?['history']as List?)??[]).isEmpty)const Text('No bank transactions yet.',style:TextStyle(color:Colors.white54))])),
      const SizedBox(height:12),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[const Text('Inventory',style:TextStyle(fontSize:18,fontWeight:FontWeight.w800)),const SizedBox(height:6),for(final x in inv)ListTile(contentPadding:EdgeInsets.zero,leading:Icon(x['category']=='food'?Icons.restaurant_outlined:x['category']=='weapon'?Icons.shield_outlined:Icons.inventory_2_outlined,color:gold),title:Text(x['name']??''),subtitle:Text('${x['category']??'other'}${x['category']=='food'?' • +${x['food_restore']??0} hunger':''}',style:const TextStyle(color:Colors.white54,fontSize:11)),trailing:Text('×${x['quantity']}')) ,if(inv.isEmpty)const Text('Your inventory is empty.',style:TextStyle(color:Colors.white54))])),
      const SizedBox(height:12),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[const Text('Global Shop',style:TextStyle(fontSize:18,fontWeight:FontWeight.w800)),const SizedBox(height:6),for(final x in items)ListTile(contentPadding:EdgeInsets.zero,leading:Icon(x['category']=='food'?Icons.restaurant_outlined:x['category']=='weapon'?Icons.shield_outlined:Icons.shopping_bag_outlined,color:gold),title:Text(x['name']??''),subtitle:Text('${x['category']??'other'} • ${x['description']??''}\n${x['price']??0} WC',style:const TextStyle(color:Colors.white54)),trailing:FilledButton(onPressed:busy?null:()=>buy(x),child:const Text('Buy'))),if(items.isEmpty)const Text('Shop is empty.',style:TextStyle(color:Colors.white54))]))
    ]);
  }
  Widget mini(String a,String b)=>Padding(padding:const EdgeInsets.only(bottom:10),child:glass(context,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[Text(a,style:const TextStyle(color:Colors.white54,fontSize:12)),const SizedBox(height:5),Text(b,style:const TextStyle(fontWeight:FontWeight.w800))])));
}

class OwnerAdminPage extends StatefulWidget{
  final WoodsApi api;
  const OwnerAdminPage({super.key,required this.api});
  @override State<OwnerAdminPage> createState()=>_OwnerAdminState();
}

class _OwnerAdminState extends State<OwnerAdminPage>{
  Map<String,dynamic>? data;
  String audience='all';
  final title=TextEditingController(),message=TextEditingController(),action=TextEditingController();
  final shopName=TextEditingController(),shopDescription=TextEditingController(),shopPrice=TextEditingController(text:'0'),shopStock=TextEditingController(text:'-1'),shopFoodRestore=TextEditingController(text:'25');
  String shopCategory='other';
  final premiumUser=TextEditingController(),premiumDays=TextEditingController(text:'30');
  bool sending=false,shopBusy=false,premiumBusy=false,themeBusy=false;
  String selectedTheme='default';

  @override void initState(){super.initState();load();}
  @override void dispose(){
    title.dispose();message.dispose();action.dispose();
    shopName.dispose();shopDescription.dispose();shopPrice.dispose();shopStock.dispose();shopFoodRestore.dispose();
    premiumUser.dispose();premiumDays.dispose();super.dispose();
  }

  Future<void> load()async{
    try{data=await widget.api.admin();}
    catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    try{final theme=await widget.api.theme();selectedTheme=(theme['theme']??'default').toString();globalSeasonTheme.value=selectedTheme;}catch(_){}
    if(mounted)setState((){});
  }

  Future<void> applySeasonTheme()async{
    setState(()=>themeBusy=true);
    try{final result=await widget.api.adminSetTheme(selectedTheme);globalSeasonTheme.value=(result['theme']??selectedTheme).toString();if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text('${result['label']??'Theme'} applied globally.')));}
    catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>themeBusy=false);}
  }

  Future<void> send()async{
    if(title.text.trim().isEmpty||message.text.trim().isEmpty){
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Enter a notification title and message.')));return;
    }
    setState(()=>sending=true);
    try{
      final r=await widget.api.adminSendNotification(audience,title.text.trim(),message.text.trim(),actionUrl:action.text.trim());
      if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text('Notification sent to ${r['recipients']??0} users • ${r['pushed']??0} push devices.')));
      title.clear();message.clear();action.clear();await load();
    }catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>sending=false);}
  }

  Future<void> addShopItem()async{
    final name=shopName.text.trim();
    if(name.isEmpty){ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Item name is required.')));return;}
    final price=int.tryParse(shopPrice.text.trim()),stock=int.tryParse(shopStock.text.trim()),foodRestore=int.tryParse(shopFoodRestore.text.trim())??0;
    if(price==null||stock==null||price<0||foodRestore<0||foodRestore>100){ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Enter valid price and stock.')));return;}
    setState(()=>shopBusy=true);
    try{
      await widget.api.adminShopCreate(name,shopDescription.text.trim(),price,stock,shopCategory,foodRestore);
      shopName.clear();shopDescription.clear();shopPrice.text='0';shopStock.text='-1';shopFoodRestore.text='25';shopCategory='other';
      if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Global item created.')));
      await load();
    }catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>shopBusy=false);}
  }

  Future<void> editShopItem(Map<String,dynamic> item)async{
    final name=TextEditingController(text:'${item['name']??''}');
    final desc=TextEditingController(text:'${item['description']??''}');
    final price=TextEditingController(text:'${item['price']??0}');
    final stock=TextEditingController(text:'${item['stock']??-1}');
    final foodRestore=TextEditingController(text:'${item['food_restore']??0}');
    String category='${item['category']??'other'}';
    try{
      final ok=await showDialog<bool>(context:context,builder:(c)=>AlertDialog(
        title:const Text('Edit Global Item'),
        content:SingleChildScrollView(child:Column(children:[
          TextField(controller:name,decoration:const InputDecoration(labelText:'Name')),
          TextField(controller:desc,maxLines:3,decoration:const InputDecoration(labelText:'Description')),
          TextField(controller:price,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Price')),
          TextField(controller:stock,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Stock (-1 unlimited)')),
          DropdownButtonFormField<String>(value:category,decoration:const InputDecoration(labelText:'Type'),items:const[DropdownMenuItem(value:'food',child:Text('Food')),DropdownMenuItem(value:'weapon',child:Text('Weapon')),DropdownMenuItem(value:'other',child:Text('Other'))],onChanged:(v){category=v??'other';}),
          TextField(controller:foodRestore,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Food restore (0-100)')),
        ])),
        actions:[
          TextButton(onPressed:()=>Navigator.pop(c,false),child:const Text('Cancel')),
          FilledButton(onPressed:()=>Navigator.pop(c,true),child:const Text('Save')),
        ],
      ));
      if(ok!=true)return;
      final p=int.tryParse(price.text.trim()),s=int.tryParse(stock.text.trim()),fr=int.tryParse(foodRestore.text.trim())??0;
      if(name.text.trim().isEmpty||p==null||s==null||p<0||fr<0||fr>100){if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Enter valid item data.')));return;}
      setState(()=>shopBusy=true);
      await widget.api.adminShopEdit(int.parse('${item['id']}'),name.text.trim(),desc.text.trim(),p,s,category,fr);
      if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Global item updated.')));
      await load();
    }catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{name.dispose();desc.dispose();price.dispose();stock.dispose();foodRestore.dispose();if(mounted)setState(()=>shopBusy=false);}
  }

  Future<void> deleteShopItem(Map<String,dynamic> item)async{
    final ok=await showDialog<bool>(context:context,builder:(c)=>AlertDialog(
      title:const Text('Remove Global Item?'),
      content:Text('Remove ${item['name']??'this item'} from the global shop?'),
      actions:[TextButton(onPressed:()=>Navigator.pop(c,false),child:const Text('Cancel')),FilledButton(onPressed:()=>Navigator.pop(c,true),child:const Text('Remove'))],
    ));
    if(ok!=true)return;
    setState(()=>shopBusy=true);
    try{await widget.api.adminShopDelete(int.parse('${item['id']}'));if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Global item removed.')));await load();}
    catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>shopBusy=false);}
  }

  Future<void> grantPremium()async{
    final uid=premiumUser.text.trim(),days=int.tryParse(premiumDays.text.trim());
    if(uid.isEmpty||int.tryParse(uid)==null||days==null||days<1){ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Enter a valid Discord user ID and duration.')));return;}
    setState(()=>premiumBusy=true);
    try{
      await widget.api.adminGrantPremium(uid,days);
      if(mounted)ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content:Text('Premium granted / extended.')));
      premiumUser.clear();premiumDays.text='30';await load();
    }catch(e){if(mounted)ScaffoldMessenger.of(context).showSnackBar(SnackBar(content:Text(e.toString())));}
    finally{if(mounted)setState(()=>premiumBusy=false);}
  }

  @override Widget build(BuildContext c){
    final list=(data?['notifications']as List?)?.cast<Map<String,dynamic>>()??[];
    final shop=(data?['shop']as List?)?.cast<Map<String,dynamic>>()??[];
    return Scaffold(appBar:AppBar(title:const Text('Owner Admin Panel')),body:ListView(padding:const EdgeInsets.all(18),children:[
      const Text('WOODSCLUB OWNER PANEL',style:TextStyle(fontSize:28,fontWeight:FontWeight.w900)),const SizedBox(height:7),
      const Text('Global control. This area affects WoodsClub globally.',style:TextStyle(color:Colors.white54)),
      const SizedBox(height:6),const Text('OWNER VERIFIED',style:TextStyle(color:gold,fontWeight:FontWeight.w800,fontSize:12)),
      const SizedBox(height:18),
      Row(children:[
        Expanded(child:adminStat(c,'USERS','${data?['users']??0}')),
        const SizedBox(width:10),Expanded(child:adminStat(c,'PREMIUM RECORDS','${data?['premium_users']??0}')),
      ]),
      const SizedBox(height:10),
      Row(children:[
        Expanded(child:adminStat(c,'GLOBAL ACCOUNTS','${data?['global_accounts']??0}')),
        const SizedBox(width:10),Expanded(child:adminStat(c,'TOTAL CIRCULATION','${data?['total_circulation']??0} WC')),
      ]),
      const SizedBox(height:18),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        const Row(children:[Icon(Icons.palette_outlined,color:gold),SizedBox(width:10),Expanded(child:Text('SEASONAL THEME MANAGER',style:TextStyle(fontSize:20,fontWeight:FontWeight.w900)))]),
        const SizedBox(height:5),
        const Text('Choose the global WoodsClub app theme. It syncs for all app users and the website.',style:TextStyle(color:Colors.white54,height:1.4)),
        const SizedBox(height:12),
        DropdownButtonFormField<String>(
          value:selectedTheme,
          decoration:const InputDecoration(labelText:'Active global theme'),
          items:const[
            DropdownMenuItem(value:'default',child:Text('✦ Classic WoodsClub')),
            DropdownMenuItem(value:'winter',child:Text('❄️ Winter Wonderland')),
            DropdownMenuItem(value:'spring',child:Text('🌸 Spring Bloom')),
            DropdownMenuItem(value:'summer',child:Text('☀️ Summer Glow')),
            DropdownMenuItem(value:'autumn',child:Text('🍂 Autumn Leaves')),
          ],
          onChanged:themeBusy?null:(v){if(v!=null)setState(()=>selectedTheme=v);},
        ),
        const SizedBox(height:12),
        SizedBox(width:double.infinity,height:48,child:FilledButton.icon(
          onPressed:themeBusy?null:applySeasonTheme,
          icon:themeBusy?const SizedBox(width:18,height:18,child:CircularProgressIndicator(strokeWidth:2)):const Icon(Icons.public_rounded),
          label:const Text('Apply theme to everyone'),
        )),
      ])),
      const SizedBox(height:18),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        const Text('GLOBAL SHOP',style:TextStyle(fontSize:21,fontWeight:FontWeight.w900)),const SizedBox(height:5),
        const Text('Owner-controlled inventory',style:TextStyle(color:Colors.white54)),
        const SizedBox(height:14),
        for(final item in shop)Padding(padding:const EdgeInsets.only(bottom:9),child:Container(padding:const EdgeInsets.all(12),decoration:BoxDecoration(borderRadius:BorderRadius.circular(16),border:Border.all(color:Colors.white10)),child:Row(children:[
          Expanded(child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
            Text(item['name']??'',style:const TextStyle(fontWeight:FontWeight.w800)),
            const SizedBox(height:3),Text('${item['price']??0} WC • Stock ${item['stock']??-1}',style:const TextStyle(color:Colors.white54,fontSize:12)),
            if((item['description']??'').toString().isNotEmpty)Text(item['description']??'',style:const TextStyle(color:Colors.white38,fontSize:11)),
          ])),
          IconButton(onPressed:shopBusy?null:()=>editShopItem(item),icon:const Icon(Icons.edit_outlined)),
          IconButton(onPressed:shopBusy?null:()=>deleteShopItem(item),icon:const Icon(Icons.delete_outline)),
        ]))),
        const Divider(height:22),
        const Text('Add global item',style:TextStyle(fontWeight:FontWeight.w800)),
        const SizedBox(height:8),
        TextField(controller:shopName,decoration:const InputDecoration(labelText:'Name')),
        const SizedBox(height:8),TextField(controller:shopDescription,maxLines:2,decoration:const InputDecoration(labelText:'Description')),
        const SizedBox(height:8),
        Row(children:[Expanded(child:TextField(controller:shopPrice,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Price'))),const SizedBox(width:10),Expanded(child:TextField(controller:shopStock,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Stock (-1 unlimited)')))]),
        DropdownButtonFormField<String>(value:shopCategory,decoration:const InputDecoration(labelText:'Type'),items:const[DropdownMenuItem(value:'food',child:Text('Food')),DropdownMenuItem(value:'weapon',child:Text('Weapon')),DropdownMenuItem(value:'other',child:Text('Other'))],onChanged:(v)=>setState(()=>shopCategory=v??'other')),
        const SizedBox(height:8),TextField(controller:shopFoodRestore,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Food restore (0-100)')),
        const SizedBox(height:12),
        SizedBox(width:double.infinity,height:48,child:FilledButton(onPressed:shopBusy?null:addShopItem,child:const Text('Add global item'))),
      ])),
      const SizedBox(height:18),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        const Text('PREMIUM',style:TextStyle(fontSize:21,fontWeight:FontWeight.w900)),const SizedBox(height:5),
        const Text('Grant / extend user-based Premium',style:TextStyle(color:Colors.white54)),
        const SizedBox(height:12),
        TextField(controller:premiumUser,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Discord user ID')),
        const SizedBox(height:8),TextField(controller:premiumDays,keyboardType:TextInputType.number,decoration:const InputDecoration(labelText:'Duration in days')),
        const SizedBox(height:12),
        SizedBox(width:double.infinity,height:48,child:FilledButton(onPressed:premiumBusy?null:grantPremium,child:const Text('Grant / extend Premium'))),
        const SizedBox(height:8),const Text('Protected system • Server admins cannot grant themselves Premium or modify the global shop.',style:TextStyle(color:Colors.white30,fontSize:11)),
      ])),
      const SizedBox(height:22),
      glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        const Text('NOTIFICATION STUDIO',style:TextStyle(fontSize:21,fontWeight:FontWeight.w900)),const SizedBox(height:5),
        const Text('Global push and in-app announcements.',style:TextStyle(color:Colors.white54)),const SizedBox(height:12),
        DropdownButtonFormField<String>(value:audience,decoration:const InputDecoration(labelText:'Audience'),items:const[
          DropdownMenuItem(value:'all',child:Text('All Users')),
          DropdownMenuItem(value:'premium',child:Text('Premium Users')),
          DropdownMenuItem(value:'free',child:Text('Free Users')),
        ],onChanged:(v)=>setState(()=>audience=v??'all')),
        const SizedBox(height:10),TextField(controller:title,decoration:const InputDecoration(labelText:'Notification title')),
        const SizedBox(height:10),TextField(controller:message,maxLines:5,decoration:const InputDecoration(labelText:'Notification message')),
        const SizedBox(height:10),TextField(controller:action,decoration:const InputDecoration(labelText:'Action URL (optional)')),
        const SizedBox(height:14),SizedBox(width:double.infinity,height:52,child:FilledButton(onPressed:sending?null:send,child:sending?const CircularProgressIndicator():const Text('Send notification',style:TextStyle(fontWeight:FontWeight.w800))))
      ])),
      const SizedBox(height:22),const Text('Notification History',style:TextStyle(fontSize:20,fontWeight:FontWeight.w800)),const SizedBox(height:10),
      for(final n in list)Padding(padding:const EdgeInsets.only(bottom:10),child:glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        Row(children:[Expanded(child:Text(n['title']??'',style:const TextStyle(fontWeight:FontWeight.w800))),Text((n['audience']??'all').toString().toUpperCase(),style:const TextStyle(color:gold,fontSize:10,fontWeight:FontWeight.w800))]),
        const SizedBox(height:6),Text(n['message']??'',style:const TextStyle(color:Colors.white60,height:1.35)),const SizedBox(height:6),Text(n['created_at']??'',style:const TextStyle(color:Colors.white30,fontSize:11)),
      ])))
    ]));
  }

  Widget adminStat(BuildContext c,String a,String b)=>glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
    Text(a,style:const TextStyle(color:Colors.white54,fontSize:11)),const SizedBox(height:5),Text(b,style:const TextStyle(fontSize:20,fontWeight:FontWeight.w900))
  ]));
}

class NotificationView extends StatelessWidget{
  final WoodsApi api;
  final Map<String,dynamic>? feed;
  final Future<void> Function() onReload;
  const NotificationView({super.key,required this.api,required this.feed,required this.onReload});
  @override Widget build(BuildContext c){
    final list=(feed?['notifications']as List?)?.cast<Map<String,dynamic>>()??[];
    return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
      const Text('Notification Center',style:TextStyle(fontSize:30,fontWeight:FontWeight.w900)),
      Row(mainAxisAlignment:MainAxisAlignment.spaceBetween,children:[
        Text('${feed?['unread_count']??0} unread',style:const TextStyle(color:Colors.white54)),
        TextButton(onPressed:()async{await api.readAll();await onReload();},child:const Text('Mark all read'))
      ]),
      for(final n in list)Padding(
        padding:const EdgeInsets.only(bottom:10),
        child:InkWell(
          onTap:()async{
            await api.readNotification(n['id']);
            await openNotificationActionUrl(n['action_url']?.toString());
            await onReload();
          },
          child:glass(c,Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
            Row(children:[
              Expanded(child:Text(n['title']??'',style:const TextStyle(fontWeight:FontWeight.w800,fontSize:16))),
              if((n['action_url']??'').toString().trim().isNotEmpty)
                const Icon(Icons.open_in_new_rounded,color:gold,size:17)
            ]),
            const SizedBox(height:5),
            Text(n['message']??'',style:const TextStyle(color:Colors.white54,height:1.35)),
            const SizedBox(height:7),
            Text(n['created_at']??'',style:const TextStyle(color:Colors.white30,fontSize:11))
          ]))
        )
      )
    ]);
  }
}

Widget glass(BuildContext c,Widget child)=>Container(padding:const EdgeInsets.all(18),decoration:BoxDecoration(gradient:LinearGradient(begin:Alignment.topLeft,end:Alignment.bottomRight,colors:[Color(0xD90D1640),Color(0xCC05091F)]),borderRadius:BorderRadius.circular(22),border:Border.all(color:Color(0x557C3AED)),boxShadow:[BoxShadow(color:Color(0x4D000000),blurRadius:28,offset:const Offset(0,12)),BoxShadow(color:Color(0x247C3AED),blurRadius:30)]),child:child);

class GalaxyPainter extends CustomPainter{
  @override void paint(Canvas canvas,Size size){
    final r=Offset.zero&size;
    final bg=Paint()..shader=const LinearGradient(begin:Alignment.topLeft,end:Alignment.bottomRight,colors:[Color(0xFF02030B),Color(0xFF07113A),Color(0xFF02030B)]).createShader(r);
    canvas.drawRect(r,bg);
    void glow(Offset p,double radius,Color c){final paint=Paint()..shader=RadialGradient(colors:[c.withOpacity(.30),c.withOpacity(.08),Colors.transparent]).createShader(Rect.fromCircle(center:p,radius:radius));canvas.drawCircle(p,radius,paint);}
    glow(Offset(size.width*.15,size.height*.18),size.width*.58,const Color(0xFF7C3AED));
    glow(Offset(size.width*.90,size.height*.34),size.width*.62,const Color(0xFF2563EB));
    glow(Offset(size.width*.45,size.height*.64),size.width*.72,const Color(0xFFA855F7));
    final neb=Paint()..style=PaintingStyle.stroke..strokeWidth=size.width*.075..strokeCap=StrokeCap.round..color=const Color(0x227C3AED);
    final path=Path()..moveTo(-size.width*.1,size.height*.52)..cubicTo(size.width*.25,size.height*.30,size.width*.45,size.height*.60,size.width*.65,size.height*.48)..cubicTo(size.width*.82,size.height*.35,size.width*.96,size.height*.45,size.width*1.1,size.height*.28);
    canvas.drawPath(path,neb);
    final stars=Paint()..color=Colors.white;
    final points=<Offset>[];
    for(int i=0;i<95;i++){final x=((i*83)%1000)/1000*size.width;final y=((i*137+41)%1000)/1000*size.height;points.add(Offset(x,y));}
    for(int i=0;i<points.length;i++){final p=points[i];stars.color=(i%7==0?const Color(0xFF93C5FD):i%11==0?const Color(0xFFC4B5FD):Colors.white).withOpacity(i%5==0 ? .85 : .45);canvas.drawCircle(p,i%9==0?1.35:.65,stars);}
  }
  @override bool shouldRepaint(covariant GalaxyPainter oldDelegate)=>false;
}

class GalaxyBackdrop extends StatelessWidget{
  final Widget child;
  const GalaxyBackdrop({super.key,required this.child});
  @override Widget build(BuildContext context)=>ValueListenableBuilder<String>(
    valueListenable:globalSeasonTheme,
    builder:(context,season,_) {
      final accent=switch(season){
        'winter'=>const Color(0xFF38BDF8),
        'spring'=>const Color(0xFFF472B6),
        'summer'=>const Color(0xFFFBBF24),
        'autumn'=>const Color(0xFFFB923C),
        _=>const Color(0xFF7C3AED),
      };
      return Stack(fit:StackFit.expand,children:[
        Positioned.fill(child:CustomPaint(painter:GalaxyPainter())),
        Positioned.fill(child:DecoratedBox(decoration:BoxDecoration(
          gradient:RadialGradient(center:const Alignment(-.8,-.9),radius:1.15,colors:[accent.withOpacity(.20),Colors.transparent]),
        ))),
        Positioned.fill(child:DecoratedBox(decoration:BoxDecoration(gradient:LinearGradient(begin:Alignment.topCenter,end:Alignment.bottomCenter,colors:[Colors.transparent,Color(0x33000000)])))),
        child,
      ]);
    },
  );
}

class LogoMark extends StatelessWidget{final double size;const LogoMark({super.key,required this.size});@override Widget build(BuildContext c)=>ClipRRect(borderRadius:BorderRadius.circular(size*.25),child:Image.asset('assets/woodsclub_logo.jpg',width:size,height:size,fit:BoxFit.cover,errorBuilder:(_,__,___)=>Container(width:size,height:size,decoration:BoxDecoration(borderRadius:BorderRadius.circular(size*.25),color:panel,border:Border.all(color:gold.withOpacity(.65),width:1.3)),child:Center(child:Text('W',style:TextStyle(fontSize:size*.52,fontWeight:FontWeight.w900,fontStyle:FontStyle.italic,color:gold))))));}
