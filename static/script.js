/* static/script.js */

document.addEventListener('DOMContentLoaded', () => {
    // Элементы DOM
    const authSection = document.getElementById('auth-section');
    const chatSection = document.getElementById('chat-section');
    const userIdInput = document.getElementById('user-id');
    const startBtn = document.getElementById('start-btn');
    const authError = document.getElementById('auth-error');
    const chatHistory = document.getElementById('chat-history');
    const messageInput = document.getElementById('message-input');
    const sendBtn = document.getElementById('send-btn');
    const resetBtn = document.getElementById('reset-btn');

    // Состояние
    let currentUserId = null;
    let isWaitingForResponse = false;

    // Вспомогательная функция показа временного уведомления
    function showToast(message, isError = true) {
        const toast = document.createElement('div');
        toast.className = 'toast-error';
        toast.textContent = message;
        document.body.appendChild(toast);
        setTimeout(() => toast.remove(), 3000);
    }

    // Очистка истории чата
    function clearChatHistory() {
        chatHistory.innerHTML = '';
    }

    // Добавление сообщения в историю
    function addMessage(role, content, recommendations = null) {
        const messageDiv = document.createElement('div');
        messageDiv.className = `message ${role}`;

        const contentDiv = document.createElement('div');
        contentDiv.className = 'message-content';
        contentDiv.textContent = content;
        messageDiv.appendChild(contentDiv);

        // Если есть рекомендации, добавляем карточки
        if (recommendations && recommendations.length > 0) {
            const recContainer = document.createElement('div');
            recContainer.className = 'recommendations-container';

            recommendations.forEach(course => {
                const card = document.createElement('div');
                card.className = 'recommendation-card';

                const title = document.createElement('div');
                title.className = 'recommendation-title';
                title.textContent = course.name || 'Без названия';

                const desc = document.createElement('div');
                desc.className = 'recommendation-description';
                desc.textContent = course.description || 'Описание отсутствует';

                const price = document.createElement('div');
                price.className = 'recommendation-price';
                const finalPrice = course.final_price;
                price.textContent = finalPrice !== undefined ? `${finalPrice.toFixed(2)} ₽` : 'Цена не указана';

                card.appendChild(title);
                card.appendChild(desc);
                card.appendChild(price);
                recContainer.appendChild(card);
            });

            messageDiv.appendChild(recContainer);
        }

        chatHistory.appendChild(messageDiv);
        // Прокрутка вниз
        chatHistory.scrollTop = chatHistory.scrollHeight;
    }

    // Показать/скрыть секции
    function showChatSection() {
        authSection.classList.add('hidden');
        chatSection.classList.remove('hidden');
    }

    function showAuthSection() {
        chatSection.classList.add('hidden');
        authSection.classList.remove('hidden');
        currentUserId = null;
        clearChatHistory();
        userIdInput.value = '';
        authError.textContent = '';
    }

    // Обработка начала диалога
    async function handleStart() {
        const userId = userIdInput.value.trim();
        if (!userId) {
            authError.textContent = 'Введите ID пользователя';
            return;
        }

        const userIdNum = parseInt(userId, 10);
        if (isNaN(userIdNum) || userIdNum <= 0) {
            authError.textContent = 'ID должен быть положительным числом';
            return;
        }

        // Блокируем кнопку на время запроса
        startBtn.disabled = true;
        authError.textContent = '';

        try {
            const response = await fetch(`/start?user_id=${userIdNum}`, {
                method: 'POST',
                headers: {
                    'Accept': 'application/json',
                },
            });

            if (!response.ok) {
                if (response.status === 404) {
                    authError.textContent = 'Пользователь не найден';
                } else {
                    const errorText = await response.text();
                    authError.textContent = `Ошибка: ${response.status} ${errorText}`;
                }
                return;
            }

            const data = await response.json();
            // Сохраняем ID и переключаемся на чат
            currentUserId = userIdNum;
            showChatSection();
            clearChatHistory();

            // Отображаем приветственное сообщение ассистента
            if (data.reply) {
                addMessage('assistant', data.reply, data.recommendations);  // ← передаём рекомендации
            }

            // Фокус на поле ввода
            messageInput.focus();

        } catch (error) {
            console.error('Ошибка при старте:', error);
            authError.textContent = 'Ошибка соединения с сервером';
        } finally {
            startBtn.disabled = false;
        }
    }

    // Отправка сообщения
    async function handleSendMessage() {
        if (!currentUserId) {
            showToast('Сначала начните диалог');
            return;
        }

        const text = messageInput.value.trim();
        if (!text) return;

        if (isWaitingForResponse) {
            showToast('Дождитесь ответа ассистента');
            return;
        }

        // Блокируем ввод и кнопку
        isWaitingForResponse = true;
        sendBtn.disabled = true;
        messageInput.disabled = true;

        // Добавляем сообщение пользователя
        addMessage('user', text);

        // Очищаем поле ввода
        messageInput.value = '';

        try {
            const response = await fetch('/chat', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Accept': 'application/json',
                },
                body: JSON.stringify({
                    user_id: currentUserId,
                    text: text
                }),
            });

            if (!response.ok) {
                let errorMsg = `Ошибка сервера: ${response.status}`;
                try {
                    const errorData = await response.json();
                    errorMsg = errorData.detail || errorMsg;
                } catch (e) {
                    // игнорируем
                }
                showToast(errorMsg);
                // Удаляем последнее сообщение пользователя? Нет, оставим как есть.
                return;
            }

            const data = await response.json();
            // Добавляем ответ ассистента с рекомендациями
            addMessage('assistant', data.reply || 'Нет ответа', data.recommendations);

        } catch (error) {
            console.error('Ошибка при отправке сообщения:', error);
            showToast('Ошибка сети или сервер недоступен');
        } finally {
            isWaitingForResponse = false;
            sendBtn.disabled = false;
            messageInput.disabled = false;
            messageInput.focus();
        }
    }

    // Сброс к начальному экрану
    function handleReset() {
        if (isWaitingForResponse) return;
        showAuthSection();
        currentUserId = null;
    }

    // Обработчики событий
    startBtn.addEventListener('click', handleStart);

    sendBtn.addEventListener('click', handleSendMessage);

    messageInput.addEventListener('keypress', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!isWaitingForResponse && currentUserId) {
                handleSendMessage();
            }
        }
    });

    resetBtn.addEventListener('click', handleReset);

    // Разрешить ввод только цифр для поля user_id
    userIdInput.addEventListener('keypress', (e) => {
        const char = String.fromCharCode(e.which);
        if (!/[0-9]/.test(char)) {
            e.preventDefault();
        }
    });

    // При загрузке показываем секцию авторизации
    showAuthSection();
});