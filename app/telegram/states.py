from aiogram.fsm.state import State, StatesGroup


class CompanyForm(StatesGroup):
    name = State()
    inn = State()
    kpp = State()
    days = State()


class DateForm(StatesGroup):
    day = State()
