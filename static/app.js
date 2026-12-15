// Ngữ cảnh lấy từ lịch sử SQL của đúng cuộc trò chuyện ở phía server.
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const form = byId('chatForm');
  const input = byId('messageInput');
  const sendButton = byId('sendButton');
  const chatInner = byId('chatInner');
  const messages = byId('messages');
  const sidebar = byId('sidebar');
  const overlay = byId('overlay');
  const authBackdrop = byId('authBackdrop');
  const profileBackdrop = byId('profileBackdrop');
  const authForm = byId('authForm');
  const authFeedback = byId('authFeedback');
  const profileFeedback = byId('profileFeedback');
  const authName = byId('authName');
  const authEmail = byId('authEmail');
  const authPassword = byId('authPassword');
  const authSubmit = byId('authSubmit');
  const historyList = byId('historyList');
  const historyEmpty = byId('historyEmpty');
  const historyFeedback = byId('historyFeedback');
  const retryHistory = byId('retryHistory');
  let presets = [];
  let conversations = [];
  let activeConversationId = null;
  let currentUser = null;
  let authMode = 'login';
  let loading = false;
  let sending = null;
  let conversationVersion = 0;
  let historyVersion = 0;
  let userVersion = 0;
  let deleting = new Map();
  let controller = null;

  function addTurn(role, text, subtitle = '') {
    const row = document.createElement('div');
    row.className = 'turn ' + role;
    if (role === 'assistant') {
      const avatar = document.createElement('div');
      avatar.className = 'avatar';
      avatar.textContent = '✦';
      row.appendChild(avatar);
    }
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = text;
    if (subtitle) {
      const sub = document.createElement('span');
      sub.className = 'question-subtitle';
      sub.textContent = subtitle;
      bubble.appendChild(sub);
    }
    row.appendChild(bubble);
    chatInner.appendChild(row);
    messages.scrollTop = messages.scrollHeight;
    return row;
  }

  function sampleQuestions() {
    const questions = presets.length >= 2
      ? presets.slice(0, 2).map(preset => preset.message)
      : ['iPhone 16 Pro Max giá bao nhiêu?', 'Samsung Galaxy S24 Ultra có bao nhiêu RAM?'];
    return questions.map((question, index) => (index + 1) + '. ' + question).join('\n');
  }

  function showIntro() {
    addTurn('assistant', sampleQuestions());
  }

  function answerNote(data) {
    // Nguồn "pdf" là câu trả lời trực tiếp, không phải lỗi hay chế độ dự phòng.
    const labels = {
      'rag': 'Nguồn: PDF · Gemini hỗ trợ trả lời',
      'pdf': 'Nguồn: PDF',
      'clarification': 'Cần làm rõ câu hỏi',
      'pdf-fallback': 'Nguồn: PDF · trả lời dự phòng'
    };
    return [labels[data.source], data.notice].filter(Boolean).join(' · ');
  }

  function updateComposer() {
    input.disabled = !currentUser || loading || deleting.has(activeConversationId);
    sendButton.disabled = input.disabled || Boolean(sending);
  }

  function renderHistory() {
    historyList.replaceChildren();
    historyEmpty.hidden = !currentUser || conversations.length > 0;
    for (const conversation of conversations) {
      const row = document.createElement('div');
      row.className = 'history-row';
      row.dataset.conversationId = conversation.id;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'history-item';
      button.dataset.conversationId = conversation.id;
      button.title = conversation.title;
      button.disabled = deleting.has(conversation.id);
      if (conversation.id === activeConversationId) button.setAttribute('aria-current', 'true');
      const title = document.createElement('span');
      title.textContent = conversation.title;
      const time = document.createElement('small');
      const date = new Date(conversation.updated_at);
      time.textContent = date.toLocaleString('vi-VN', {dateStyle: 'short', timeStyle: 'short'});
      button.append(title, time);
      button.addEventListener('click', () => openConversation(conversation.id));
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'history-delete';
      remove.textContent = deleting.has(conversation.id) ? '…' : 'Xóa';
      remove.title = 'Xóa cuộc trò chuyện';
      remove.setAttribute('aria-label', 'Xóa cuộc trò chuyện: ' + conversation.title);
      remove.disabled = deleting.has(conversation.id);
      remove.addEventListener('click', () => deleteConversation(conversation.id));
      row.append(button, remove);
      historyList.appendChild(row);
    }
  }

  function removeConversationFromView(id) {
    historyVersion++; // Loại bỏ phản hồi danh sách cũ đang trên đường về.
    conversations = conversations.filter(item => item.id !== id);
    if (sending?.conversationId === id) {
      sending.discarded = true;
      sending = null;
    }
    if (activeConversationId === id) {
      resetCurrentChat(); // Đồng thời vô hiệu hóa GET chi tiết cũ.
      showIntro();
      messages.scrollTop = 0;
    }
    renderHistory();
    updateComposer();
  }

  async function deleteConversation(id) {
    const conversation = conversations.find(item => item.id === id);
    if (!currentUser || !conversation || deleting.has(id)) return;
    if (!confirm('Xóa cuộc trò chuyện “' + conversation.title + '” và toàn bộ tin nhắn?\n' +
                 'Bạn không thể hoàn tác thao tác này.')) return;
    const operation = {userVersion};
    deleting.set(id, operation);
    historyFeedback.textContent = '';
    updateComposer();
    renderHistory();
    try {
      await api('/api/conversations/' + encodeURIComponent(id), undefined, undefined, 'DELETE',
        {'If-Match': '"' + conversation.created_at + '"'});
      if (operation.userVersion !== userVersion) return;
      removeConversationFromView(id);
      historyFeedback.textContent = 'Đã xóa cuộc trò chuyện.';
      retryHistory.hidden = true;
    } catch (error) {
      if (operation.userVersion !== userVersion) return;
      if (error.status === 404) {
        // Cuộc này có thể đã được xóa từ tab khác.
        removeConversationFromView(id);
        historyFeedback.textContent = 'Cuộc trò chuyện này không còn tồn tại.';
      } else {
        historyFeedback.textContent = error instanceof TypeError
          ? 'Chưa xác nhận được việc xóa. Hãy tải lại lịch sử để kiểm tra.' : error.message;
        retryHistory.hidden = false;
      }
    } finally {
      if (deleting.get(id) === operation) {
        deleting.delete(id);
        renderHistory();
        updateComposer();
      }
    }
  }

  function rememberConversation(conversation) {
    historyVersion++;
    historyFeedback.textContent = '';
    retryHistory.hidden = true;
    conversations = conversations.filter(item => item.id !== conversation.id);
    conversations.push(conversation);
    conversations.sort((a, b) => b.updated_at.localeCompare(a.updated_at) ||
      b.id.localeCompare(a.id, undefined, {numeric: true}));
    renderHistory();
  }

  async function openConversation(id) {
    if (!currentUser || deleting.has(id)) return;
    resetCurrentChat();
    const version = conversationVersion;
    activeConversationId = id;
    loading = true;
    updateComposer();
    renderHistory();
    closeSidebar();
    const waiting = addTurn('assistant', 'Đang tải cuộc trò chuyện...');
    controller = new AbortController();
    try {
      const data = await api('/api/conversations/' + encodeURIComponent(id), undefined, controller.signal);
      if (version !== conversationVersion) return;
      chatInner.replaceChildren();
      for (const turn of data.turns) {
        addTurn('user', turn.question);
        addTurn('assistant', turn.answer, answerNote(turn));
      }
      if (!data.turns.length) showIntro();
      messages.scrollTop = messages.scrollHeight;
    } catch (error) {
      if (version !== conversationVersion || error.name === 'AbortError') return;
      activeConversationId = null;
      waiting.remove();
      addTurn('assistant', error.message);
      renderHistory();
    } finally {
      if (version === conversationVersion) {
        loading = false;
        controller = null;
        updateComposer();
      }
    }
  }

  async function loadHistory(restoreLatest = false) {
    if (!currentUser) return;
    const userId = currentUser.id;
    const version = conversationVersion;
    const revision = ++historyVersion;
    historyFeedback.textContent = 'Đang tải lịch sử...';
    retryHistory.hidden = true;
    if (restoreLatest) {
      loading = true;
      updateComposer();
    }
    try {
      const data = await api('/api/conversations');
      if (currentUser?.id !== userId || revision !== historyVersion) return;
      conversations = data.conversations;
      historyFeedback.textContent = '';
      if (activeConversationId && !conversations.some(item => item.id === activeConversationId)) {
        removeConversationFromView(activeConversationId);
      }
      renderHistory();
      if (restoreLatest && version === conversationVersion && conversations.length) {
        await openConversation(conversations[0].id);
      }
    } catch (error) {
      if (currentUser?.id !== userId || revision !== historyVersion) return;
      historyFeedback.textContent = error.message;
      retryHistory.hidden = false;
    } finally {
      if (version === conversationVersion) {
        loading = false;
        updateComposer();
      }
    }
  }

  function addThinking() {
    const row = addTurn('assistant', '');
    const dots = document.createElement('div');
    dots.className = 'typing';
    dots.setAttribute('aria-label', 'Đang xử lý');
    for (let i = 0; i < 3; i++) dots.appendChild(document.createElement('i'));
    row.querySelector('.bubble').appendChild(dots);
    return row;
  }

  function closeSidebar() {
    sidebar.classList.remove('open');
    overlay.hidden = true;
  }

  function resetCurrentChat() {
    conversationVersion++;
    if (controller) controller.abort();
    controller = null;
    activeConversationId = null;
    loading = false;
    chatInner.replaceChildren();
    chatInner.removeAttribute('aria-busy');
    input.value = '';
    input.style.height = '';
    updateComposer();
  }

  function setUser(user) {
    currentUser = user;
    userVersion++;
    deleting = new Map();
    sending = null;
    conversations = [];
    historyVersion++;
    historyFeedback.textContent = user ? '' : 'Đăng nhập để xem lịch sử của bạn.';
    retryHistory.hidden = true;
    const display = user?.name || 'Khách';
    byId('accountName').textContent = display;
    byId('accountEmail').textContent = user?.email || 'Chưa đăng nhập';
    byId('accountAvatar').textContent = display.slice(0, 1).toUpperCase();
    authBackdrop.hidden = Boolean(user);
    profileBackdrop.hidden = true;
    resetCurrentChat();
    renderHistory();
    if (user) {
      showIntro();
      input.focus();
      messages.scrollTop = 0;
      loadHistory(true);
    } else {
      addTurn('assistant', 'Vui lòng đăng nhập hoặc đăng ký để sử dụng Chatbot.');
    }
  }

  async function bootAuth() {
    // Câu mẫu chỉ là gợi ý: API gợi ý hỏng cũng không khóa chức năng chat.
    const configPromise = fetch('/api/chat-config').then(async response => {
      if (!response.ok) return;
      const config = await response.json();
      if (Array.isArray(config.questions)) {
        presets = config.questions.filter(item => typeof item.message === 'string' && item.message.trim());
      }
    }).catch(() => { presets = []; });
    try {
      const response = await fetch('/api/me');
      const data = await response.json();
      await configPromise;
      setUser(response.ok ? data.user : null);
      if (!response.ok) authFeedback.textContent = data.error || 'Chưa kết nối được database SQL.';
    } catch {
      presets = [];
      setUser(null);
      authFeedback.textContent = 'Không tải được dữ liệu. Hãy chạy lại python web.py rồi tải lại trang.';
    }
  }

  async function api(url, payload, signal, method, extraHeaders = {}) {
    const requestedUser = currentUser;
    const response = await fetch(url, {
      method: method || (payload === undefined ? 'GET' : 'POST'),
      headers: {...(payload === undefined ? {} : {'Content-Type': 'application/json'}), ...extraHeaders},
      body: payload === undefined ? undefined : JSON.stringify(payload),
      signal
    });
    let data;
    try { data = await response.json(); }
    catch { throw new Error('Máy chủ trả dữ liệu không hợp lệ.'); }
    if (response.status === 401 && currentUser && currentUser === requestedUser) {
      switchAuthMode('login');
      setUser(null);
      authFeedback.textContent = 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.';
    }
    if (!response.ok) {
      const error = new Error(data.error || 'Yêu cầu thất bại.');
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function switchAuthMode(mode) {
    authMode = mode;
    byId('tabLogin').classList.toggle('active', mode === 'login');
    byId('tabRegister').classList.toggle('active', mode === 'register');
    byId('nameLabel').hidden = mode !== 'register';
    authName.required = mode === 'register';
    authPassword.autocomplete = mode === 'login' ? 'current-password' : 'new-password';
    authSubmit.textContent = mode === 'login' ? 'Đăng nhập' : 'Đăng ký';
    byId('authTitle').textContent = mode === 'login' ? 'Đăng nhập vào Chatbot' : 'Tạo tài khoản Chatbot';
    authFeedback.textContent = '';
  }

  byId('tabLogin').addEventListener('click', () => switchAuthMode('login'));
  byId('tabRegister').addEventListener('click', () => switchAuthMode('register'));
  authForm.addEventListener('submit', async event => {
    event.preventDefault();
    authSubmit.disabled = true;
    authFeedback.textContent = '';
    try {
      const payload = {email: authEmail.value, password: authPassword.value};
      if (authMode === 'register') payload.name = authName.value;
      const data = await api(authMode === 'login' ? '/api/login' : '/api/register', payload);
      authPassword.value = '';
      setUser(data.user);
    } catch (error) {
      authFeedback.textContent = error.message;
    } finally {
      authSubmit.disabled = false;
    }
  });

  byId('accountButton').addEventListener('click', () => {
    if (!currentUser) { authBackdrop.hidden = false; return; }
    profileFeedback.textContent = '';
    byId('profileName').value = currentUser.name;
    byId('profileEmail').textContent = currentUser.email;
    byId('oldPassword').value = '';
    byId('newPassword').value = '';
    profileBackdrop.hidden = false;
  });
  byId('closeProfile').addEventListener('click', () => { profileBackdrop.hidden = true; });
  profileBackdrop.addEventListener('click', event => {
    if (event.target === profileBackdrop) profileBackdrop.hidden = true;
  });

  byId('nameForm').addEventListener('submit', async event => {
    event.preventDefault();
    profileFeedback.textContent = '';
    try {
      const data = await api('/api/account/name', {name: byId('profileName').value});
      currentUser = data.user;
      byId('accountName').textContent = currentUser.name;
      byId('accountAvatar').textContent = currentUser.name.slice(0, 1).toUpperCase();
      profileFeedback.style.color = '#237443';
      profileFeedback.textContent = 'Đã cập nhật tên hiển thị.';
    } catch (error) {
      profileFeedback.style.color = '#b32b2b';
      profileFeedback.textContent = error.message;
    }
  });

  byId('passwordForm').addEventListener('submit', async event => {
    event.preventDefault();
    profileFeedback.textContent = '';
    try {
      await api('/api/account/password', {
        old_password: byId('oldPassword').value,
        new_password: byId('newPassword').value
      });
      switchAuthMode('login');
      setUser(null);
      authFeedback.textContent = 'Đã đổi mật khẩu. Vui lòng đăng nhập lại.';
    } catch (error) {
      profileFeedback.style.color = '#b32b2b';
      profileFeedback.textContent = error.message;
    }
  });

  byId('logoutButton').addEventListener('click', async () => {
    try {
      await api('/api/logout', {});
      switchAuthMode('login');
      setUser(null);
    } catch (error) {
      profileFeedback.textContent = error.message;
    }
  });

  async function send(text) {
    const question = text.trim();
    if (!currentUser) { authBackdrop.hidden = false; return; }
    if (!question || sending || loading || deleting.has(activeConversationId)) return;
    if (question.length > 1000) {
      addTurn('assistant', 'Câu hỏi chỉ được tối đa 1.000 ký tự.');
      return;
    }
    const request = {userId: currentUser.id, version: conversationVersion,
      conversationId: activeConversationId};
    sending = request;
    updateComposer();
    input.value = '';
    input.style.height = '';
    closeSidebar();
    chatInner.setAttribute('aria-busy', 'true');
    addTurn('user', question);
    const waiting = addThinking();
    try {
      // Server tự lấy ngữ cảnh SQL đúng tài khoản/cuộc chat, không tin history từ client.
      // Không hủy POST khi đổi cuộc chat: backend vẫn có thể đang lưu kết quả.
      const data = await api('/api/chat', {
        message: question, conversation_id: request.conversationId
      });
      if (request.discarded || currentUser?.id !== request.userId) return;
      rememberConversation(data.conversation);
      if (request.version !== conversationVersion) {
        // Nếu vừa mở lại chính cuộc đang xử lý, đọc bản đã lưu thay vì ghép nhầm DOM.
        if (activeConversationId === data.conversation_id) openConversation(activeConversationId);
        return;
      }
      activeConversationId = data.conversation_id;
      renderHistory();
      waiting.remove();
      addTurn('assistant', data.answer, answerNote(data));
    } catch (error) {
      if (request.discarded || request.version !== conversationVersion || currentUser?.id !== request.userId) return;
      waiting.remove();
      addTurn('assistant', error instanceof TypeError
        ? 'Không kết nối được máy chủ. Hãy tải lại lịch sử trước khi gửi lại câu hỏi.'
        : error.message);
    } finally {
      if (sending === request) {
        sending = null;
        updateComposer();
      }
      if (request.version === conversationVersion) {
        chatInner.removeAttribute('aria-busy');
        input.focus();
      }
    }
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    send(input.value);
  });
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      send(input.value);
    }
  });
  input.addEventListener('input', () => {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, 138) + 'px';
  });
  byId('newChat').addEventListener('click', () => {
    resetCurrentChat();
    renderHistory();
    if (currentUser) {
      showIntro();
      messages.scrollTop = 0;
    } else {
      addTurn('assistant', 'Vui lòng đăng nhập hoặc đăng ký để sử dụng Chatbot.');
    }
    closeSidebar();
    input.focus();
  });
  retryHistory.addEventListener('click', () => loadHistory());
  byId('openSidebar').addEventListener('click', () => {
    sidebar.classList.add('open');
    overlay.hidden = false;
  });
  overlay.addEventListener('click', closeSidebar);
  switchAuthMode('login');
  bootAuth();
})();
