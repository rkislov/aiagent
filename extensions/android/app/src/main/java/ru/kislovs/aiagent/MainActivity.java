package ru.kislovs.aiagent;

import android.Manifest;
import android.app.*;
import android.content.*;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.hardware.biometrics.*;
import android.net.Uri;
import android.os.*;
import android.provider.Settings;
import android.text.InputType;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import java.io.*;
import java.net.URI;
import javax.net.ssl.HttpsURLConnection;
import java.util.Locale;
import static android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG;

/** HTTPS web client. The locked state never starts a WebView or restores its saved state. */
public final class MainActivity extends Activity {
    private static final int PICK = 42, MIC = 43, SAVE = 44;
    private static final int ACCENT = 0xff6146d6, BG = 0xfff4f4fb, INK = 0xff202139;
    private FrameLayout root;
    private LinearLayout gate;
    private TextView message;
    private Button unlock, setup;
    private WebView web;
    private String server;
    private CancellationSignal prompt;
    private boolean open;
    private ValueCallback<Uri[]> files;
    private PermissionRequest microphone;
    private String loginHost;
    private Uri[] selectedFiles;
    private boolean selectionReady;
    private AlertDialog popup;
    private String download;
    private Uri destination;

    private int dp(int value) {return Math.round(value * getResources().getDisplayMetrics().density);}

    private TextView text(String content, int size) {
        TextView view = new TextView(this);
        view.setText(content);
        view.setTextSize(size);
        view.setGravity(Gravity.CENTER);
        view.setTextColor(INK);
        view.setPadding(0,dp(9),0,dp(9));
        gate.addView(view);
        return view;
    }

    private Button button(String label, boolean primary, View.OnClickListener action) {
        Button view = new Button(this);
        view.setText(label);
        view.setTextSize(16);
        view.setAllCaps(false);
        view.setTextColor(primary ? Color.WHITE : ACCENT);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(primary ? ACCENT : Color.TRANSPARENT);
        bg.setCornerRadius(dp(18));
        view.setBackground(bg);
        view.setOnClickListener(action);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1, dp(54));
        params.topMargin=dp(12);
        gate.addView(view,params);
        return view;
    }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        root = new FrameLayout(this);
        root.setBackgroundColor(BG);
        root.setOnApplyWindowInsetsListener((v,insets)->{
            android.graphics.Insets edges=insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime()
                | WindowInsets.Type.displayCutout());
            v.setPadding(edges.left,edges.top,edges.right,edges.bottom);
            return insets;
        });
        gate = new LinearLayout(this);
        gate.setOrientation(LinearLayout.VERTICAL);
        gate.setGravity(Gravity.CENTER);
        gate.setBackgroundColor(BG);
        gate.setPadding(dp(32),dp(10),dp(32),dp(10));
        root.addView(gate,new FrameLayout.LayoutParams(-1,-1));
        ImageView icon = new ImageView(this);
        icon.setImageResource(R.drawable.aiagent);
        gate.addView(icon,dp(78),dp(78));
        text("aiagent",31).setTypeface(null,1);
        message = text("",16);
        unlock = button("Разблокировать",true,v->authenticate());
        setup = button("Настроить биометрию",false,v->{
            Intent intent = new Intent(Settings.ACTION_BIOMETRIC_ENROLL)
                .putExtra(Settings.EXTRA_BIOMETRIC_AUTHENTICATORS_ALLOWED,BIOMETRIC_STRONG);
            try {startActivity(intent);} catch (ActivityNotFoundException e) {
                startActivity(new Intent(Settings.ACTION_SECURITY_SETTINGS));
            }
        });
        server = getPreferences(0).getString("server","https://ai.kislovs.ru");
        setContentView(root);
        if (Build.VERSION.SDK_INT >= 33) getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
            android.window.OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::goBack);
    }

    private void goBack() {
        if (open && web!=null && web.canGoBack()) web.goBack();
        else moveTaskToBack(true);
    }

    @Override public void onBackPressed(){goBack();}
    @Override protected void onResume(){
        super.onResume();
        if (!open && prompt==null) authenticate();
    }

    @Override protected void onPause(){
        // A fast switch to another application can skip onStop.
        if(open)lock();
        super.onPause();
    }

    private void lock(){
        open=false;
        if(popup!=null){popup.dismiss();popup=null;}
        if(web!=null){web.setVisibility(View.INVISIBLE);web.onPause();}
        gate.setVisibility(View.VISIBLE);
    }

    @Override protected void onStop(){
        if(prompt!=null){prompt.cancel();prompt=null;}
        lock();
        super.onStop();
    }

    private void authenticate() {
        if(prompt!=null)return;
        int available = getSystemService(BiometricManager.class).canAuthenticate(BIOMETRIC_STRONG);
        boolean enrolled=available==BiometricManager.BIOMETRIC_SUCCESS;
        unlock.setEnabled(enrolled);
        unlock.setAlpha(enrolled?1f:0.45f);
        setup.setVisibility(enrolled?View.GONE:View.VISIBLE);
        if (!enrolled) {
            message.setText(available==BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED ?
                "Добавьте отпечаток пальца или поддерживаемое распознавание лица в настройках устройства." :
                "Для входа нужна биометрия класса 3. Проверьте датчик и настройки устройства.");
            return;
        }
        message.setText("Подтвердите личность, чтобы открыть рабочее пространство.");
        CancellationSignal signal = new CancellationSignal();
        prompt=signal;
        new BiometricPrompt.Builder(this).setTitle("Вход в aiagent")
            .setSubtitle("Отпечаток пальца или распознавание лица")
            .setAllowedAuthenticators(BIOMETRIC_STRONG)
            .setNegativeButton("Отмена",getMainExecutor(),(dialog,which)->{
                if(prompt==signal)prompt=null;
            }).build().authenticate(signal,getMainExecutor(),new BiometricPrompt.AuthenticationCallback(){
                @Override public void onAuthenticationError(int code,CharSequence reason){
                    if(prompt==signal){prompt=null;message.setText(reason);}
                }
                @Override public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result){
                    if(prompt!=signal || signal.isCanceled() || isFinishing() || isDestroyed())return;
                    prompt=null;open=true;
                    if(web==null)createBrowser();
                    gate.setVisibility(View.GONE);
                    web.setVisibility(View.VISIBLE);
                    web.onResume();
                    if(selectionReady)deliverFiles();
                    if(destination!=null)saveFile();
                }
            });
    }

    private static String origin(String value){
        try {
            URI uri=URI.create(value);
            if(!"https".equalsIgnoreCase(uri.getScheme()) || uri.getRawUserInfo()!=null || uri.getHost()==null)
                return "";
            return "https://"+uri.getHost().toLowerCase(Locale.ROOT)+(uri.getPort()==-1||uri.getPort()==443?"":":"+uri.getPort());
        }catch(IllegalArgumentException ex){return "";}
    }

    private void serverDialog(){
        EditText field=new EditText(this);
        field.setText(server);
        field.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);
        AlertDialog dialog=new AlertDialog.Builder(this).setTitle("Сервер aiagent")
            .setView(field).setPositiveButton("Открыть",null).setNegativeButton("Отмена",null).show();
        popup=dialog;
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
            String value=field.getText().toString().trim().replaceFirst("/$","");
            if(origin(value).isEmpty() || !origin(value).equalsIgnoreCase(value)){
                field.setError("Укажите HTTPS-адрес без пути"); return;
            }
            if(!open)return;
            server=origin(value);
            getPreferences(0).edit().putString("server",server).apply();
            loginHost=null;
            web.loadUrl(server+"/");
            web.clearHistory();
            dialog.dismiss();
        });
    }

    @SuppressWarnings("SetJavaScriptEnabled")
    private void createBrowser(){
        LinearLayout main=new LinearLayout(this);
        main.setOrientation(LinearLayout.VERTICAL);
        TextView address=new TextView(this);
        address.setTextColor(ACCENT);
        address.setGravity(Gravity.CENTER);
        address.setTextSize(14);
        address.setOnClickListener(v->serverDialog());
        main.addView(address,-1,dp(44));
        web=new WebView(this);
        main.addView(web,new LinearLayout.LayoutParams(-1,0,1));
        root.addView(main,0,new FrameLayout.LayoutParams(-1,-1));
        WebSettings settings=web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web,false);
        web.setWebViewClient(new WebViewClient(){
            @Override public void onPageStarted(WebView view,String url,android.graphics.Bitmap icon){
                address.setText(origin(url).replace("https://","")+"   ▾");
                if(server.equals(origin(url)))loginHost=null;
            }
            @Override public boolean shouldOverrideUrlLoading(WebView w,WebResourceRequest r){
                String target=origin(r.getUrl().toString());
                if(!r.isForMainFrame())return true;
                if(target.isEmpty()||!open)return true;
                if(server.equals(target)||target.equals(loginHost))return false;
                if(r.getUrl().getPath().endsWith("/protocol/openid-connect/auth")){
                    popup=new AlertDialog.Builder(MainActivity.this).setTitle("Корпоративный вход")
                        .setMessage("Перейти на сервер авторизации "+target+"?")
                        .setPositiveButton("Перейти",(d,i)->{if(open){loginHost=target;web.loadUrl(r.getUrl().toString());}})
                        .setNegativeButton("Отмена",null).show();
                }else if(r.hasGesture()){
                    try{startActivity(new Intent(Intent.ACTION_VIEW,r.getUrl()));}catch(ActivityNotFoundException ignored){}
                }
                return true;
            }
            @Override public void onReceivedError(WebView w,WebResourceRequest r,WebResourceError e){
                if(r.isForMainFrame())Toast.makeText(MainActivity.this,"Проверьте сеть и адрес сервера",Toast.LENGTH_LONG).show();
            }
        });
        web.setWebChromeClient(new WebChromeClient(){
            @Override public boolean onShowFileChooser(WebView w,ValueCallback<Uri[]> callback,FileChooserParams params){
                if(!open||!server.equals(origin(w.getUrl()))||files!=null)return false;
                files=callback;
                Intent intent=new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,params.getMode()==FileChooserParams.MODE_OPEN_MULTIPLE);
                startActivityForResult(intent,PICK);
                return true;
            }
            @Override public void onPermissionRequest(PermissionRequest r){
                if(!open||!server.equals(origin(r.getOrigin().toString()))||microphone!=null||
                    !java.util.Arrays.asList(r.getResources()).contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)){
                    r.deny();return;
                }
                microphone=r;
                requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO},MIC);
            }
            @Override public void onPermissionRequestCanceled(PermissionRequest r){if(microphone==r)microphone=null;}
        });
        web.setDownloadListener((url,agent,disposition,mime,length)->{
            if(!open || download!=null || !server.equals(origin(web.getUrl())))return;
            if(!server.equals(origin(url))){
                Toast.makeText(this,"Для сохранения этого файла откройте сайт в браузере.",Toast.LENGTH_LONG).show();
                return;
            }
            download=url;
            Intent save=new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType(mime==null?"application/octet-stream":mime)
                .putExtra(Intent.EXTRA_TITLE,URLUtil.guessFileName(url,disposition,mime));
            try{startActivityForResult(save,SAVE);}
            catch(ActivityNotFoundException e){download=null;}
        });
        web.loadUrl(server+"/");
    }

    private void saveFile(){
        String source=download;
        Uri output=destination;
        download=null;destination=null;
        if(!server.equals(origin(source)) || !"content".equals(output.getScheme()))return;
        String cookies=CookieManager.getInstance().getCookie(source);
        new Thread(()->{
            HttpsURLConnection http=null;
            try{
                http=(HttpsURLConnection)URI.create(source).toURL().openConnection();
                http.setInstanceFollowRedirects(false);
                http.setConnectTimeout(15000);
                http.setReadTimeout(60000);
                if(cookies!=null)http.setRequestProperty("Cookie",cookies);
                if(http.getResponseCode()!=200)throw new IOException();
                try(InputStream in=http.getInputStream();OutputStream out=getContentResolver().openOutputStream(output)){
                    if(out==null)throw new IOException();
                    byte[] buffer=new byte[65536];
                    for(int n;(n=in.read(buffer))!=-1;)out.write(buffer,0,n);
                }
                inform("Файл сохранён");
            }catch(IOException|RuntimeException e){inform("Не удалось сохранить файл. Повторите загрузку.");}
            finally{if(http!=null)http.disconnect();}
        },"aiagent-download").start();
    }

    private void inform(String text){
        runOnUiThread(()->{if(open)Toast.makeText(this,text,Toast.LENGTH_LONG).show();});
    }

    @Override public void onRequestPermissionsResult(int code,String[] names,int[] results){
        super.onRequestPermissionsResult(code,names,results);
        if(code==MIC&&microphone!=null){
            if(open && results.length>0&&results[0]==PackageManager.PERMISSION_GRANTED)
                microphone.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
            else microphone.deny();
            microphone=null;
        }
    }

    @Override protected void onActivityResult(int requestCode,int resultCode,Intent data){
        super.onActivityResult(requestCode,resultCode,data);
        if(requestCode==SAVE && download!=null){
            destination=resultCode==RESULT_OK&&data!=null?data.getData():null;
            if(destination==null)download=null;
            else if(open)saveFile();
            return;
        }
        if(requestCode!=PICK||files==null)return;
        selectedFiles=WebChromeClient.FileChooserParams.parseResult(resultCode,data);
        if(resultCode==RESULT_OK&&data!=null&&data.getClipData()!=null){
            ClipData items=data.getClipData();
            selectedFiles=new Uri[items.getItemCount()];
            for(int i=0;i<items.getItemCount();i++)selectedFiles[i]=items.getItemAt(i).getUri();
        }
        selectionReady=true;
        if(open)deliverFiles();
    }

    private void deliverFiles(){
        if(files!=null)files.onReceiveValue(selectedFiles);
        files=null;selectedFiles=null;selectionReady=false;
    }

    @Override protected void onDestroy(){
        if(files!=null)files.onReceiveValue(null);
        if(web!=null)web.destroy();
        super.onDestroy();
    }
}
